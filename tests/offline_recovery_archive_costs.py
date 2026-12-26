"""Bounded synthetic service costs and real Windows storage contention.

No runtime/GUI/provider is imported. Setup, quiet timings and diagnostic read
counts are separate. Fresh processes are not OS-cache-cold measurements.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import aurora_input_recovery as recovery
import psutil

PROFILES = {'legacy': (0, 0, 1000), 'representative': (2, 1000, 1000), 'limit': (7, 10000, 10000)}


def identity(n):
    return dict(client_id='archive-cost-fixture', request_id=str(n), message_id=str(n))


def payload(n):
    return f'Synthetic archive cost input {n}'


def record(n):
    text = payload(n)
    return recovery.identity_key(identity(n)), dict(text_sha256=recovery.text_digest(text),
        text_chars=len(text), phase='cancelled', attempt=1)


def build_fixture(work, profile):
    segments, per_segment, active = PROFILES[profile]
    path = work / 'recovery.json'
    directory = path.with_name(path.name+'.archives')
    directory.mkdir()
    references = []
    for index in range(segments):
        records = dict(record(index*per_segment+n) for n in range(per_segment))
        raw = json.dumps(dict(schema_version=recovery.ARCHIVE_SEGMENT_SCHEMA, records=records),
                         sort_keys=True, ensure_ascii=True, separators=(',', ':')).encode()
        digest = hashlib.sha256(raw).hexdigest()
        descriptor = dict(schema_version=recovery.ARCHIVE_SEGMENT_SCHEMA, filename=digest+'.json',
                          sha256=digest, bytes=len(raw), record_count=len(records))
        (directory/descriptor['filename']).write_bytes(raw)
        references.append(descriptor)
    first_active = segments*per_segment
    document = dict(schema_version=recovery.ARCHIVE_SCHEMA if segments else recovery.COMPACT_SCHEMA,
                    rows={}, tombstones=dict(record(first_active+n) for n in range(active)))
    if segments:
        document['archives'] = references
    path.write_text(json.dumps(document), encoding='utf-8')
    return path, dict(segments_before=segments, identities_before=first_active, active_identities=active,
                      archive_bytes_before=sum(d['bytes'] for d in references), active_bytes_before=path.stat().st_size)


def fingerprint(path):
    files = [path] + list(path.with_name(path.name+'.archives').glob('*')) + list(path.with_name(path.name+'.originals').glob('*'))
    return {str(p.relative_to(path.parent)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files if p.is_file()}


def run_cost(work, profile):
    checks, samples = [], {}
    def check(name, value):
        assert value, name
        checks.append(name)
    def timed(name, operation):
        cpu, start = time.process_time(), time.perf_counter()
        result = operation()
        samples.setdefault(name, []).append(dict(wall_ms=(time.perf_counter()-start)*1000,
                                                  cpu_ms=(time.process_time()-cpu)*1000))
        return result

    setup = time.perf_counter()
    path, shape = build_fixture(work, profile)
    setup_seconds = time.perf_counter()-setup
    before = fingerprint(path)
    for _ in range(3):
        owner = timed('open_before', lambda: recovery.InputRecovery(path, allow_archives=True))
        owner.close()
    owner = recovery.InputRecovery(path, allow_archives=True)
    try:
        for _ in range(3):
            check('duplicate suppressed before activation', timed('duplicate_before', lambda: owner.admit(payload(0), identity(0))) is False)
            result = timed('metadata_before', owner.inspect_storage)
            check('metadata coverage complete', result['complete'] and not result['contents_verified'])
            preview = timed('preview', lambda: owner.archive_activation_preview(shape['active_identities']))
        check('read-only costs preserve source tree', fingerprint(path) == before)
        original = path.read_bytes()
        applied = timed('activation', lambda: owner.activate_archive(shape['active_identities'], preview['version']))
        check('activation preserves original bytes', recovery.read_recovery_original(
            path.with_name(path.name+'.originals'), applied['original']) == original)
        check('activation moves all selected identities', applied['actual_slots_freed'] == shape['active_identities'] and not owner.tombstones)
        shape.update(segments_after=len(owner.archives), identities_after=sum(d['record_count'] for d in owner.archives),
                     archive_bytes_after=sum(d['bytes'] for d in owner.archives), active_bytes_after=path.stat().st_size)
        for _ in range(3):
            check('duplicate suppressed after activation', timed('duplicate_after', lambda: owner.admit(payload(0), identity(0))) is False)
            result = timed('metadata_after', owner.inspect_storage)
            check('observed manifest count exact', result['declared_archive_identities'] == shape['identities_after'])
        # Diagnostic attribution is outside all quiet timing samples.
        count = []
        reader = recovery.read_archive_segment
        def counted(directory, descriptor):
            count.append(descriptor['bytes'])
            return reader(directory, descriptor)
        with patch.object(recovery, 'read_archive_segment', side_effect=counted):
            check('diagnostic duplicate still suppressed', owner.admit(payload(0), identity(0)) is False)
        check('diagnostic verifies every referenced segment', len(count) == len(owner.archives))
        diagnostic = dict(segment_reads=len(count), encoded_bytes=sum(count))
        count.clear()
        with patch.object(recovery, 'read_archive_segment', side_effect=counted):
            owner.inspect_storage()
        check('metadata inspection avoids segment body reads', not count)
        owner.close()
        for _ in range(3):
            opened = timed('open_after', lambda: recovery.InputRecovery(path, allow_archives=True))
            opened.close()
        owner = recovery.InputRecovery(path, allow_archives=True)
        if profile == 'limit':
            check('actual segment and identity ceilings reached', len(owner.archives) == 8 and shape['identities_after'] == 80000)
            n = 90000
            check('full archive still admits within active capacity', owner.admit(payload(n), identity(n)))
            row = owner.snapshot()['entries'][0]
            owner.act(row['entry_id'], row['version'])
            compact = owner.compaction_preview(0, 1)
            owner.compact(0, 1, compact['version'])
            full_before = fingerprint(path)
            try:
                owner.archive_activation_preview(1)
            except ValueError:
                pass
            else:
                raise AssertionError('Ninth archive should reject')
            check('ninth archive rejection preserves every object', fingerprint(path) == full_before)
            report = owner.inspect_storage()['archives']
            check('full object cap explicitly reported', report['capacity_state'] == 'at_or_over_limit' and report['new_object_slots_upper_bound'] == 0)
    finally:
        owner.close()
    memory = psutil.Process().memory_info()
    return dict(profile=profile, setup_seconds=setup_seconds, shape=shape, samples=samples,
                diagnostic_duplicate=diagnostic, rss_after_bytes=memory.rss,
                process_peak_working_set_bytes=getattr(memory, 'peak_wset', None), checks=checks)


def hold_file(path, ready, release):
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    # Active snapshot: allow reads/writes, refuse delete/rename. Segment: refuse reads too.
    share = 3 if path.name == 'recovery.json' else 0
    handle = create(str(path), 0x80000000, share, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        ready.write_text('held')
        deadline = time.monotonic()+35
        while not release.exists():
            if time.monotonic() >= deadline:
                raise TimeoutError('Parent did not release bounded file holder')
            time.sleep(.02)
    finally:
        close(handle)


def run_contention(work):
    assert os.name == 'nt', 'Windows sharing tests require Windows'
    checks, children = [], []
    def check(name, value):
        assert value, name
        checks.append(name)
    path, _ = build_fixture(work, 'representative')
    owner = recovery.InputRecovery(path, allow_archives=True)
    proc = None
    def launch(args):
        proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), *args], cwd=ROOT,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        children.append(dict(pid=proc.pid, started_at_epoch=psutil.Process(proc.pid).create_time()))
        return proc
    def stop_holder():
        (work/'release').write_text('release')
        out, err = proc.communicate(timeout=8)
        check('owned holder released successfully', proc.returncode == 0)
        if err:
            raise AssertionError(err[-1000:])
    def holder(target):
        for name in ('ready','release'):
            (work/name).unlink(missing_ok=True)
        proc = launch(['--hold',str(target),'--ready',str(work/'ready'),'--release',str(work/'release')])
        until = time.monotonic()+10
        while not (work/'ready').exists():
            if proc.poll() is not None or time.monotonic() > until:
                if proc.poll() is None: proc.kill()
                out, err = proc.communicate(timeout=5)
                raise AssertionError('holder readiness: '+err[-1000:])
            time.sleep(.02)
        return proc
    try:
        before = fingerprint(path)
        before_bytes = path.read_bytes()
        for _ in range(2):
            proc = launch(['--contender',str(path)])
            out, err = proc.communicate(timeout=10)
            check('second process cannot acquire live owner lease', proc.returncode == 0 and json.loads(out)['opened'] is False)
        check('lease contention preserves store tree', fingerprint(path) == before)
        segment = path.with_name(path.name+'.archives') / owner.archives[0]['filename']
        proc = holder(segment)
        try:
            owner.admit(payload(0), identity(0))
        except PermissionError:
            pass
        else:
            raise AssertionError('Locked segment must not use cached verification')
        check('read denial leaves owner open and marks verification failed', owner.lease is not None
              and owner.archive_verification['state'] == 'failed' and path.read_bytes() == before_bytes)
        stop_holder()
        check('released segment is freshly verified without repair', owner.admit(payload(0), identity(0)) is False
              and owner.archive_verification['state'] == 'passed' and fingerprint(path) == before)
        preview = owner.archive_activation_preview(1000)
        proc = holder(path)
        try:
            owner.activate_archive(1000,preview['version'])
        except recovery.RecoveryArchiveCommitUncertain:
            pass
        else:
            raise AssertionError('Windows rename denial must report uncertain attempted commit')
        check('rename denial preserves active bytes and closes owner', path.read_bytes() == before_bytes
              and owner.lease is None and owner.archive_verification['state'] == 'commit_uncertain')
        for operation in (owner.inspect_storage,lambda:owner.admit(payload(0),identity(0))):
            try:operation()
            except RuntimeError:pass
            else:raise AssertionError('Closed owner must not recover itself')
        check('failed commit preserved exact original', any(p.read_bytes()==before_bytes
            for p in path.with_name(path.name+'.originals').glob('*.json')))
        stop_holder()
        owner = recovery.InputRecovery(path,allow_archives=True)
        check('deliberate reopen sees old references and preserved duplicates', len(owner.archives)==2
              and owner.admit(payload(0),identity(0)) is False)
        fresh = owner.archive_activation_preview(1000)
        result = owner.activate_archive(1000,fresh['version'])
        check('explicit fresh activation succeeds after holder release', result['status']=='activated'
              and len(owner.archives)==3 and owner.admit(payload(2000),identity(2000)) is False)
        owner.close()
        proc=launch(['--contender',str(path)])
        out,err=proc.communicate(timeout=10)
        check('second process acquires only after owner closes',proc.returncode==0 and json.loads(out)['opened'] is True)
    finally:
        if proc is not None and proc.poll() is None:
            (work/'release').write_text('release')
            try: proc.communicate(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill();proc.communicate(timeout=5)
        owner.close()
    for child in children:
        child['pid_absent']=not psutil.pid_exists(child['pid'])
        assert child['pid_absent'],child
    return dict(profile='contention',checks=checks, ownership=children)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--worker', choices=list(PROFILES)+['contention'])
    parser.add_argument('--work', type=Path)
    parser.add_argument('--hold', type=Path)
    parser.add_argument('--ready', type=Path)
    parser.add_argument('--release', type=Path)
    parser.add_argument('--contender', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.hold:
        hold_file(args.hold,args.ready,args.release);return
    if args.contender:
        try:
            owner = recovery.InputRecovery(args.contender,allow_archives=True)
        except OSError as error:
            print(json.dumps(dict(opened=False,error_type=type(error).__name__)))
        else:
            owner.close();print(json.dumps(dict(opened=True)))
        return
    if args.worker:
        def no_network(event, values):
            if event in {'socket.connect','socket.bind','socket.getaddrinfo','socket.sendto'}:
                raise AssertionError('Network disabled in storage fixture')
        sys.addaudithook(no_network)
        result = run_contention(args.work) if args.worker == 'contention' else run_cost(args.work,args.worker)
        (args.work/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
        return
    started = time.monotonic()
    trials, ownership = [], []
    with tempfile.TemporaryDirectory(dir=ROOT,prefix='.aurora-archive-costs-') as directory:
        root = Path(directory).resolve()
        assert root.parent == ROOT.resolve()
        # Reverse the second round to reduce a simple order trend; no A/B optimization is claimed.
        schedule = ['legacy','representative','limit','limit','representative','legacy','contention']
        for index, profile in enumerate(schedule):
            work=root/str(index);work.mkdir()
            proc=None
            try:
                with (work/'worker.log').open('w',encoding='utf-8') as log:
                    proc=subprocess.Popen([sys.executable,str(Path(__file__).resolve()),'--worker',profile,'--work',str(work)],
                        cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                ownership.append(dict(pid=proc.pid,started_at_epoch=psutil.Process(proc.pid).create_time(),fixture_path=str(work)))
                proc.wait(timeout=min(100,max(.1,300-(time.monotonic()-started))))
                ownership[-1]['exit_code']=proc.returncode
                if proc.returncode:
                    raise AssertionError((work/'worker.log').read_text(encoding='utf-8')[-4000:])
                trials.append(json.loads((work/'result.json').read_text(encoding='utf-8')))
            finally:
                if proc is not None and proc.poll() is None:
                    children=psutil.Process(proc.pid).children(recursive=True)
                    for child in children:child.kill()
                    proc.kill();proc.wait(timeout=8)
                    psutil.wait_procs(children,timeout=8)
    summary={}
    for profile in PROFILES:
        matching=[trial for trial in trials if trial.get('profile')==profile]
        summary[profile]={}
        for operation in matching[0]['samples']:
            values=[sample for trial in matching for sample in trial['samples'][operation]]
            summary[profile][operation]=dict(n=len(values),wall_ms=dict(
                minimum=min(v['wall_ms'] for v in values),median=statistics.median(v['wall_ms'] for v in values),
                maximum=max(v['wall_ms'] for v in values)),cpu_median_ms=statistics.median(v['cpu_ms'] for v in values))
    report=dict(status='passed',trials=trials,summary=summary,ownership=ownership,fixture_removed=not root.exists(),
                elapsed_seconds=round(time.monotonic()-started,3),python=sys.version,platform=platform.platform(),
                source_sha256=hashlib.sha256((ROOT/'aurora_input_recovery.py').read_bytes()).hexdigest(),
                scope='Synthetic backend service only; setup separated, no OS-cache flush, no GUI/provider/native input',
                schedule=schedule)
    if args.output:args.output.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(dict(status='passed',summary=summary,checks=sum(len(t['checks']) for t in trials),
        fixture_removed=report['fixture_removed'],elapsed_seconds=report['elapsed_seconds']),indent=2))


if __name__=='__main__':main()
