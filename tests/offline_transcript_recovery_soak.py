"""Opt-in multi-generation recovery qualification in one owned synthetic archive.

No provider, input, capture or live runtime. Fresh hidden children deliberately exit
at publication boundaries. This is process-loss evidence, not power-loss proof.
"""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from aurora_recording_gate import RecordingGate
from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_metadata import MetadataEditor
from aurora_transcript_navigation_store import NavigationStore
from aurora_transcript_references import RangeReferences
from aurora_transcript_storage import storage_inventory
from aurora_transcript_storage_inspection import inspect_storage_entry
from aurora_transcript_store import TranscriptStore

CID = 'recovery-soak'
CRASH_EXIT = 84


def archive_at(root):
    root = Path(root)
    return TranscriptArchive(root.parent, root)


def fingerprint(root):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in Path(root).iterdir() if p.is_file()}


def publish(archive, request):
    plan = request['plan']; edit_id = request['edit_id']
    if request['family'] == 'metadata':
        return MetadataEditor(archive).apply(CID, plan['expected_version'], plan['changes'],
            edit_id=edit_id, preview_hash=plan['request_hash'])
    r = plan['request']
    return NavigationStore(archive).publish(CID, r['catalog_version'], r['parent_version'], r['draft'],
        edit_id=edit_id, preview_hash=plan['request_hash'])


def deny_write(*_a, **_kw):
    raise AssertionError('Restart/duplicate audit attempted a write.')


def barrier(request):
    Path(request['ready']).write_text('ready', encoding='utf-8')
    deadline = time.monotonic() + 12
    while not Path(request['release']).exists():
        if time.monotonic() > deadline: raise TimeoutError('Owned barrier deadline expired.')
        time.sleep(.01)


def worker(request):
    import aurora_transcript_archive as exports
    import aurora_transcript_metadata as metadata
    import aurora_transcript_navigation_store as navigation
    archive = archive_at(request['root']); mode = request['mode']
    if mode == 'hold':
        with RecordingGate(archive.root, exclusive=request['exclusive']):
            barrier(request)
            if request.get('abrupt'): os._exit(CRASH_EXIT)
        return dict(status='released')
    if mode == 'stage':
        original = exports.os.fsync
        def crash_after_fsync(fd):
            original(fd); os._exit(CRASH_EXIT)
        exports.os.fsync = crash_after_fsync
        with RecordingGate(archive.root, exclusive=True):
            exports.publish_file(archive.root / ('unpublished-'+uuid.uuid4().hex), [b'owned staged payload'])
        raise AssertionError('Staging failpoint was not reached.')
    if mode == 'crash':
        module = metadata if request['family'] == 'metadata' else navigation
        original = module.publish_file; point = request['point']
        def crash_after_publication(path, *a, **kw):
            result = original(path, *a, **kw)
            match = ((point == 'intent' and path.name.endswith('.intent.json')) or
                (point == 'receipt' and path.name.endswith('.receipt.json')) or
                (point == 'catalogue' and path == archive.catalog_path(CID)) or
                (point == 'revision' and path.name.startswith('navigation-revision-')) or
                (point == 'head' and path.name.startswith('navigation-head-')))
            if match: os._exit(CRASH_EXIT)
            return result
        module.publish_file = crash_after_publication
        publish(archive, request)
        raise AssertionError('Publication failpoint was not reached.')
    if mode == 'audit':
        metadata.publish_file = navigation.publish_file = exports.publish_file = deny_write
        rows = []
        for item in request['history']:
            result = publish(archive, item)
            assert result['duplicate'] and not result['replay_allowed'], result
            assert result['status'] == item['expected_status'], result
            rows.append(dict(edit_id=item['edit_id'], status=result['status'],
                current_matches=result.get('current_matches', result.get('current_catalogue_matches'))))
        return dict(status='audited', rows=rows)
    if mode == 'race':
        barrier(request)
        try: return publish(archive, request)
        except (OSError, ValueError) as error: return dict(status='rejected', error_type=type(error).__name__)
    raise ValueError('Unknown synthetic worker operation.')


class Children:
    """Only these exact hidden children are owned; every operation is bounded."""
    def __init__(self, worker_path=None):
        self.rows = []
        self.worker_path = Path(worker_path or __file__).resolve()

    def start(self, request):
        started = time.time()
        process = subprocess.Popen([sys.executable, '-B', '-X', 'utf8', str(self.worker_path), '--worker'],
            cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8',
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.rows.append((process, started, request['mode']))
        process.stdin.write(json.dumps(request)); process.stdin.close(); process.stdin = None
        return process

    def finish(self, process, code=0):
        stdout, stderr = process.communicate(timeout=18)
        assert process.returncode == code, (process.returncode, stderr[-4000:])
        return json.loads(stdout) if code == 0 else None

    def run(self, request, code=0): return self.finish(self.start(request), code)

    def ready(self, process, path):
        deadline = time.monotonic() + 8
        while not path.exists():
            if process.poll() is not None: raise AssertionError(self.finish(process))
            if time.monotonic() > deadline: raise TimeoutError('Owned worker did not reach barrier.')
            time.sleep(.01)

    def close(self):
        for process, _started, _mode in self.rows:
            if process.poll() is None:
                process.terminate()
                try: process.wait(timeout=3)
                except subprocess.TimeoutExpired: process.kill(); process.wait(timeout=3)
            for stream in (process.stdin, process.stdout, process.stderr):
                if stream is not None: stream.close()

    def evidence(self):
        return [dict(pid=p.pid, started_at_epoch=t, mode=m, exit_code=p.poll()) for p, t, m in self.rows]


def run(rounds=4, events=768):
    if type(rounds) is not int or not 1 <= rounds <= 8: raise ValueError('Use 1..8 rounds.')
    if type(events) is not int or not 64 <= events <= 2048: raise ValueError('Use 64..2048 synthetic events.')
    started = time.monotonic(); children = Children(); checks = []; history = []; cycle_proofs = []
    temp = tempfile.TemporaryDirectory(prefix='.aurora-recovery-soak-', dir=ROOT); scratch = Path(temp.name).resolve()
    assert ROOT.resolve() in scratch.parents
    proof = dict(status='failed', fixture_path=str(scratch), provider_calls=0, native_input_capture_calls=0)
    def check(name, condition):
        assert condition, name
        checks.append(name)
    def deadline():
        if time.monotonic() - started > 240: raise TimeoutError('Recovery qualification exceeded 240 seconds.')
    try:
        store = TranscriptStore(scratch/'journal'); archive = TranscriptArchive(store.root)
        for n in range(events):
            deadline(); store.append(CID, 'test', dict(text=('synthetic transcript '+str(n)+' ')*25))
        sid = archive.seal(CID)['segment']['handle']['segment_id']
        archive.compress_segment(CID, sid, publish=True, minimum_savings_percent=0)
        reference_version = archive.catalog(CID)['version']; refs = RangeReferences(archive)
        ref = refs.preview(CID, sid, reference_version, 1, 8)
        refs.publish(CID, sid, reference_version, 1, 8, preview_hash=ref['reference_id'])
        immutable = {p.name:p.read_bytes() for p in archive.root.iterdir()
            if p.name.endswith(('.jsonl', '.jsonl.gz')) or p.name.startswith('transcript-reference-')}
        journal_before = fingerprint(store.root)
        base = dict(root=str(archive.root))
        def prepare(family, label):
            version = archive.catalog(CID)['version']
            if family == 'metadata': plan = MetadataEditor(archive).preview(CID, version, dict(title=label))
            else:
                current = NavigationStore(archive).current(CID)
                draft = dict(version=1, conversation_id=CID, chapters=[dict(chapter_id='stable-chapter', title=label,
                    ranges=[dict(segment_id=sid, start_seq=1, end_seq=events)])], collections=[])
                plan = NavigationStore(archive).preview(CID, version, current['navigation_version'], draft)
            return dict(**base, family=family, plan=plan, edit_id=uuid.uuid4().hex)
        for cycle in range(rounds):
            deadline(); before_stage = set(archive.root.iterdir())
            children.run(dict(**base, mode='stage'), CRASH_EXIT)
            staged = set(archive.root.iterdir()) - before_stage
            check('staging fsync exit leaves one pending object', len(staged)==1 and next(iter(staged)).suffix=='.pending')
            for family, points in (('metadata', ('intent', 'catalogue', 'receipt')), ('navigation', ('intent', 'revision', 'head', 'receipt'))):
                for point in points:
                    deadline(); item = prepare(family, f'cycle {cycle} {family} {point}')
                    children.run(dict(item, mode='crash', point=point), CRASH_EXIT)
                    item['expected_status'] = 'applied' if point == 'receipt' else 'uncertain'
                    history.append(item); before = fingerprint(archive.root)
                    result = children.run(dict(**base, mode='audit', history=[item]))['rows'][0]
                    expected_match = 'after' if point in ('catalogue', 'head', 'receipt') else 'before'
                    check('fresh restart preserves outcome and exact current match', result['current_matches']==expected_match)
                    snapshot = storage_inventory(archive, CID)
                    prefix = 'catalog-edit-' if family == 'metadata' else 'navigation-edit-'
                    inspected = inspect_storage_entry(archive, CID, prefix+item['edit_id']+'.intent.json',
                        expected_catalog=snapshot['catalog_version'], expected_inventory=snapshot['inventory_version'])
                    check('inspector preserves restarted publication outcome', inspected['publication_status']==item['expected_status'])
                    check('restart inspection and exact duplicate write no bytes', before==fingerprint(archive.root))
            before = fingerprint(archive.root)
            audited = children.run(dict(**base, mode='audit', history=history))
            check('historical receipts and uncertainties survive later generations', len(audited['rows'])==len(history) and before==fingerprint(archive.root))
            check('original plain gzip and references unchanged', all((archive.root/name).read_bytes()==raw for name,raw in immutable.items()))
            staging = storage_inventory(archive, CID, family='staging', limit=100)
            check('pending files retained without ownership inference', staging['total']==cycle+1 and all(row['conversation_scope']=='unknown_without_content_inspection' for row in staging['hits']))
            cycle_proofs.append(dict(cycle=cycle+1, operations=len(history), staging_candidates=staging['total'], archive_entries=len(before)))
        # OS-level shared readers coexist, block writers, and survive one peer dying.
        blocked_plan = prepare('metadata', 'after shared readers')
        holds = []
        for index in range(2):
            ready=scratch/f'reader-{index}.ready'; release=scratch/f'reader-{index}.release'
            p=children.start(dict(**base, mode='hold', exclusive=False, ready=str(ready), release=str(release), abrupt=index==0))
            children.ready(p, ready); holds.append((p,release))
        before=fingerprint(archive.root)
        check('two process readers allow inventory', storage_inventory(archive,CID)['status']=='inventory')
        for index,(process,release) in enumerate(holds):
            try: publish(archive,blocked_plan)
            except OSError: pass
            else: raise AssertionError('Writer entered while a shared reader held the gate.')
            release.write_text('release');children.finish(process,CRASH_EXIT if index==0 else 0)
        check('blocked writers reserved no intent or changed bytes',before==fingerprint(archive.root))
        check('writer succeeds after last shared reader exits',publish(archive,blocked_plan)['status']=='applied')
        # Exclusive process death releases the lock without repairing anything.
        ready=scratch/'exclusive.ready';release=scratch/'exclusive.release'
        before=fingerprint(archive.root)
        holder=children.start(dict(**base,mode='hold',exclusive=True,ready=str(ready),release=str(release),abrupt=True))
        children.ready(holder,ready)
        try:storage_inventory(archive,CID)
        except OSError:pass
        else:raise AssertionError('Inventory entered an exclusive writer gate.')
        release.write_text('release');children.finish(holder,CRASH_EXIT)
        check('exclusive process loss releases gate without mutation',storage_inventory(archive,CID)['status']=='inventory' and before==fingerprint(archive.root))
        # Same-version competing writers: one reservation, never two publications.
        a=prepare('metadata','race winner');b=copy.deepcopy(a);b['edit_id']=uuid.uuid4().hex
        release=scratch/'race.release'; racers=[];before_intents=set(archive.root.glob('catalog-edit-*.intent.json'))
        for index,item in enumerate((a,b)):
            ready=scratch/f'race-{index}.ready'
            p=children.start(dict(item,mode='race',ready=str(ready),release=str(release)));children.ready(p,ready);racers.append(p)
        release.write_text('release');results=[children.finish(p) for p in racers]
        check('competing processes publish once',sorted(r['status'] for r in results)==['applied','rejected'])
        check('losing process leaves no reserved edit',len(set(archive.root.glob('catalog-edit-*.intent.json'))-before_intents)==1)
        before=fingerprint(archive.root)
        check('seal duplicate preserved',archive.seal(CID)['status']=='already_published')
        check('compression duplicate preserved',archive.compress_segment(CID,sid,publish=True)['status']=='already_published')
        check('historical reference duplicate preserved',refs.publish(CID,sid,reference_version,1,8,preview_hash=ref['reference_id'])['status']=='already_published')
        check('duplicate publications preserve archive bytes',before==fingerprint(archive.root))
        check('source journal bytes unchanged',journal_before==fingerprint(store.root))
        proof.update(status='passed',rounds=rounds,events=events,cycle_evidence=cycle_proofs,operations=len(history),
            uncertain_operations=sum(item['expected_status']=='uncertain' for item in history),
            completed_receipts=sum(item['expected_status']=='applied' for item in history),
            original_bytes=sum(len(raw) for raw in immutable.values()),checks=checks,check_count=len(checks),
            limitations=['Process death at controlled boundaries; not power-loss or filesystem durability proof.',
                'Bounded synthetic generations; not a long-running production agent session.',
                'Cooperating OS locks only; uncooperative external writers require separate qualification.'])
    except BaseException as error:
        proof.update(error_type=type(error).__name__,error=str(error),checks=checks,check_count=len(checks))
        raise
    finally:
        children.close();proof['children']=children.evidence();temp.cleanup()
        proof.update(duration_seconds=time.monotonic()-started,all_owned_children_exited=all(r['exit_code'] is not None for r in proof['children']),
            fixture_removed=not scratch.exists(),retained_resources=[])
        run.last_proof=proof
    return proof


if __name__=='__main__':
    if '--worker' in sys.argv:
        print(json.dumps(worker(json.load(sys.stdin))))
    else:
        parser=argparse.ArgumentParser(description=__doc__)
        parser.add_argument('--rounds',type=int,default=4);parser.add_argument('--events',type=int,default=768)
        parser.add_argument('--output',type=Path)
        args=parser.parse_args()
        try:result=run(args.rounds,args.events)
        finally:
            if args.output and hasattr(run,'last_proof'):
                args.output.write_text(json.dumps(run.last_proof,indent=2),encoding='utf-8')
        print(json.dumps({k:result[k] for k in ('status','rounds','events','operations','check_count','duration_seconds','all_owned_children_exited','fixture_removed')}))
