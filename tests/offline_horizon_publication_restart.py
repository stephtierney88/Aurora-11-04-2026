"""Full guarded runtimes at selective Horizon publication/receipt cut points.

Synthetic workspaces only. Real main, inbox, admission, command worker, task
codec and receipts run; native/provider paths are guarded. A deliberate save
at the fixture cut point is separate from APPLY_HORIZON_REFRESH itself.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from offline_panel_smoke import COPY_FILES, ROOT
from offline_runtime_smoke import CONTRACT_IMPORT_GUARD, CONTRACT_FIXTURE


CASES = ('admitted', 'saved_no_receipt', 'receipt_no_terminal', 'completed', 'unsaved')
FIXTURE = CONTRACT_IMPORT_GUARD + CONTRACT_FIXTURE.rsplit('runtime.main()', 1)[0] + r'''
import copy
import json
import os
from aurora_horizon_identity import HORIZON_FIELDS
runtime.pyautogui.position = lambda: SimpleNamespace(x=0, y=0)
runtime.display_message = lambda *a, **k: None
runtime.maybe_run_game_focus_recovery = lambda *a, **k: None
case, phase = os.environ['HORIZON_CASE'], os.environ['HORIZON_PHASE']
original_execute = runtime.execute_command_entry
original_terminal = runtime.record_mutation_terminal_result

def write_json(name, value):
    path = Path(name)
    temporary = path.with_suffix('.temporary')
    with temporary.open('w', encoding='utf-8') as target:
        json.dump(value, target, ensure_ascii=False)
        target.flush()
        os.fsync(target.fileno())
    os.replace(temporary, path)

def snapshot():
    ledger = getattr(runtime.agent_state, 'horizon_identity', None)
    return dict(stores={f:list(getattr(runtime.agent_state,f)) for f in HORIZON_FIELDS.values()},
        ledger=ledger.export() if ledger else None, epoch=ledger.epoch if ledger else None,
        hierarchy=copy.deepcopy(runtime.hierarchical_tasks))

def barrier(entry, result=None):
    write_json('boundary.json', dict(pid=os.getpid(), case=case, entry=entry,
        result=result, memory=snapshot()))
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        time.sleep(.02)
    raise AssertionError('Parent did not terminate the owned cut-point runtime')

def execute(entry):
    command = str(entry.get('command') or '')
    target = command.startswith('APPLY_HORIZON_REFRESH(')
    if target and phase == 'producer' and case == 'admitted':
        barrier(entry)
    if target:
        with Path('dispatches.jsonl').open('a', encoding='utf-8') as log:
            log.write(json.dumps(dict(pid=os.getpid(), request_id=entry.get('request_id')))+'\n')
    result = original_execute(entry)
    if phase == 'producer' and entry.get('request_id') == 'seed':
        runtime.parse_hierarchical_tasks('**Level 1**\n- **Plan 1**: Derived incoming', sync_horizons=False)
    if target and phase == 'producer' and case in {'saved_no_receipt','receipt_no_terminal'}:
        saved = runtime.execute_goal_file_command('SAVE_TASKS', ['tasks.json'])
        assert saved['success'], saved
        if case == 'saved_no_receipt':
            barrier(entry, result)
    write_json('snapshot.json', dict(request_id=entry.get('request_id'), memory=snapshot()))
    return result

def terminal(receipt):
    if phase == 'producer' and case == 'receipt_no_terminal' and receipt.get('request_id') == 'publication':
        barrier(receipt)
    return original_terminal(receipt)

runtime.execute_command_entry = execute
runtime.record_mutation_terminal_result = terminal
runtime.main()
'''


def run_smoke(evidence_path=None):
    sys.path.insert(0, str(ROOT))
    import psutil
    from aurora_control_plane import (append_bridge_request, append_jsonl_record,
        control_plane_paths, journal_offsets, read_jsonl_from, wait_for_command_receipt)
    from aurora_horizon_draft import SELECTION_SCHEMA
    from aurora_horizon_draft_commands import encode_preservation_draft_command
    from aurora_horizon_publication_commands import encode_preservation_publication_command

    started = time.monotonic()
    deadline = started + 300
    checks, ownership, children, cases = [], [], [], []
    process = None
    client = 'horizon_restart197'

    def check(name, condition):
        assert condition, name
        checks.append(name)

    with tempfile.TemporaryDirectory(dir=ROOT, prefix='.aurora-horizon-restart-') as directory:
        root = Path(directory).resolve()
        assert root.parent == ROOT.resolve()
        for case in CASES:
            work = root / case
            work.mkdir()
            for name in COPY_FILES:
                shutil.copy2(ROOT/name, work/name)
            (work/'fixture.py').write_text(FIXTURE, encoding='utf-8')
            paths = control_plane_paths(work)
            counter = 0

            def read(name):
                try:
                    return json.loads((work/name).read_text(encoding='utf-8-sig'))
                except (OSError, ValueError):
                    return {}

            def until(predicate, label, seconds=20):
                stop_at = min(deadline, time.monotonic()+seconds)
                while time.monotonic() < stop_at:
                    value = predicate()
                    if value:
                        return value
                    if process.poll() is not None:
                        break
                    time.sleep(.03)
                log = (work/f'runtime-{len(ownership)}.log').read_text(encoding='utf-8', errors='replace')
                raise AssertionError(f'{case}: {label}: '+log[-3500:])

            def command(text, success=True, request_id=None):
                nonlocal counter
                counter += 1
                offsets = journal_offsets(work)
                request = append_bridge_request(work, text, raw=True, client_id=client,
                    request_id=request_id or f'{case}-{counter}')
                receipt = wait_for_command_receipt(work, request['request_id'], client_id=client,
                    offsets=offsets, timeout_seconds=min(12,max(.1,deadline-time.monotonic())))
                check(case+': '+text.split('(')[0]+' receipt', receipt.get('terminal')
                    and (receipt.get('status') == 'processed') is success)
                until(lambda: read('snapshot.json').get('request_id') == request['request_id'], 'matching snapshot')
                return receipt

            def memory():
                command('SHOW_HORIZON_ENTRIES(immediate)')
                return read('snapshot.json')['memory']

            def draft():
                view = command('PREVIEW_HORIZON_REFRESH(immediate)')['memory_command_results'][0]['readback']
                choice = dict(schema_version=SELECTION_SCHEMA, snapshot_version=view['snapshot_version'], horizons={
                    'immediate': dict(current=[dict(entry_id=r['entry_id'],entry_version=r['entry_version'],
                        action='retain' if r['text']=='Operator retained' else 'remove')
                        for r in view['entries'] if r['kind']=='current'],
                        incoming=[dict(index=r['candidate_index'],action='include') for r in view['entries'] if r['kind']=='incoming'],
                        acknowledge=view['preservation_review']['horizons']['immediate']['reasons'])})
                result = command(encode_preservation_draft_command(choice))['memory_command_results'][0]['readback']
                return encode_preservation_publication_command(choice,result['draft_digest'])

            def launch(phase):
                nonlocal process
                assert process is None or process.poll() is not None
                (work/'snapshot.json').unlink(missing_ok=True)
                flags = ['--offline','--lock-live','--no-ui','--no-live-init','--init-mode','skip',
                    '--no-chat-log-echo','--no-smoke-test','--no-sound','--action-mode','none']
                env = dict(os.environ, AURORA_ENABLE_TEXT_INPUT_PROCESS='0', AURORA_AUTH_MODE='api_key',
                    AURORA_INPUT_RECOVERY='legacy', PYTHONUNBUFFERED='1', AURORA_PYTHON=sys.executable,
                    HORIZON_CASE=case,HORIZON_PHASE=phase)
                with (work/f'runtime-{len(ownership)+1}.log').open('w', encoding='utf-8') as log:
                    process = subprocess.Popen([sys.executable,str(work/'fixture.py'),*flags],cwd=work,env=env,
                        stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                ownership.append(dict(case=case,phase=phase,pid=process.pid,
                    started_at_epoch=psutil.Process(process.pid).create_time(),fixture_path=str(work)))
                until(lambda: read('aurora_control_panel_state.json').get('processes',{}).get('runtime',{}).get('pid')==process.pid,
                    'fresh runtime startup')
                state = read('aurora_control_panel_state.json')
                check(case+': '+phase+' offline/live-locked startup',not state['modes']['live'] and state['locks']['live'])
                command('SET_HORIZON_SYNC(preserve); SET_HORIZON_PROVENANCE(record)')

            def stop(crash=False):
                if process is None or process.poll() is not None:
                    if process is not None:
                        ownership[-1]['exit_code'] = process.returncode
                    return
                parent = psutil.Process(process.pid)
                assert abs(parent.create_time()-ownership[-1]['started_at_epoch']) < .01
                owned = [dict(pid=p.pid,started_at_epoch=p.create_time()) for p in parent.children(recursive=True)]
                children.extend(owned)
                if crash:
                    subprocess.run(['taskkill.exe','/PID',str(process.pid),'/T','/F'],capture_output=True,timeout=10,check=True)
                else:
                    append_bridge_request(work,'SHUTDOWN_RUNTIME()',raw=True,client_id='horizon_restart_cleanup')
                process.wait(timeout=12)
                ownership[-1].update(exit_code=process.returncode,intentional_crash=crash)
                for child in owned:
                    try:
                        p = psutil.Process(child['pid'])
                        if abs(p.create_time()-child['started_at_epoch']) < .01:
                            p.wait(timeout=5)
                    except psutil.NoSuchProcess:
                        pass

            def replay(request, expected):
                offsets = journal_offsets(work)
                append_jsonl_record(paths['inbox'], request)
                event = until(lambda: next((r for r in read_jsonl_from(paths['bridge_log'],offsets['bridge_log'])[0]
                    if r.get('request_id')==request['request_id'] and r.get('event')=='mutation_duplicate_suppressed'),None),
                    'duplicate suppression')
                check(case+': restarted admission decision',event['admission_status']==expected)
                return wait_for_command_receipt(work,request['request_id'],client_id=client,offsets=offsets,
                    timeout_seconds=8)

            try:
                launch('producer')
                command('UPDATE_PINNED_IMMEDIATE("Operator retained; Explicitly removed")',request_id='seed')
                before = memory()
                command('SAVE_TASKS(tasks.json)')
                baseline_bytes = (work/'tasks.json').read_bytes()
                raw = draft()
                offsets = journal_offsets(work)
                request = append_bridge_request(work,raw,raw=True,client_id=client,request_id='publication')
                receipt = None
                if case in {'admitted','saved_no_receipt','receipt_no_terminal'}:
                    boundary = until(lambda: read('boundary.json'), 'publication cut point')
                    check(case+': exact process/request boundary',boundary['pid']==process.pid
                        and boundary['entry']['request_id']==request['request_id']
                        and boundary['entry']['client_id']==client)
                    after = boundary['memory']
                    stop(crash=True)
                else:
                    receipt = wait_for_command_receipt(work,request['request_id'],client_id=client,offsets=offsets,timeout_seconds=12)
                    check(case+': original publication applied',receipt['memory_command_results'][0]['success'])
                    after = memory()
                    if case == 'completed':
                        command('SAVE_TASKS(tasks.json)')
                    stop()
                saved_bytes = (work/'tasks.json').read_bytes()
                persisted = json.loads(saved_bytes)
                admissions = [r for r in read_jsonl_from(paths['mutation_log'])[0]
                    if r.get('client_id')==client and r.get('request_id')=='publication']
                admission = next(r for r in admissions if r['event']=='mutation_admitted')
                terminal = [r for r in admissions if r['event']=='mutation_terminal']
                receipts = [r for r in read_jsonl_from(paths['command_log'])[0]
                    if r.get('client_id')==client and r.get('request_id')=='publication' and r.get('event')=='command_result']
                check(case+': durable admission binds exact command and envelope',
                    admission['command_digest']==hashlib.sha256(raw.strip().encode('utf-8')).hexdigest()
                    and bool(admission['admission_id']))
                check(case+': expected receipt boundary',bool(terminal)==(case in {'completed','unsaved'})
                    and bool(receipts)==(case in {'receipt_no_terminal','completed','unsaved'}))
                if receipts:
                    receipt = receipts[0]
                    check(case+': original receipt matches admission',receipt['mutation_admission_id']==admission['admission_id']
                        and receipt['command_digest']==admission['command_digest'])
                saved_change = case in {'saved_no_receipt','receipt_no_terminal','completed'}
                check(case+': save remains separate from publication',(saved_bytes!=baseline_bytes)==saved_change
                    and persisted['schema_version']=='aurora_tasks_v3')
                check(case+': expected live publication boundary',after['stores']['pinned_immediate_actions']==(
                    ['Operator retained','Explicitly removed'] if case=='admitted' else ['Operator retained','Derived incoming']))
                dispatches = (work/'dispatches.jsonl').read_bytes() if (work/'dispatches.jsonl').exists() else b''
                launch('consumer')
                check(case+': process identity changed',ownership[-1]['pid']!=ownership[-2]['pid'])
                check(case+': saved memory is not automatically loaded',memory()['stores']['pinned_immediate_actions']==[])
                command('LOAD_TASKS(tasks.json)')
                loaded = memory()
                expected_memory = after if saved_change else before
                check(case+': exact v3 rows/provenance and source survive explicit load',loaded['ledger']==expected_memory['ledger']
                    and loaded['stores']==expected_memory['stores'] and loaded['hierarchy']==expected_memory['hierarchy'])
                check(case+': restart/load rotates stale epoch',loaded['epoch']!=before['epoch'] and loaded['epoch']!=after['epoch'])
                expected = 'duplicate_uncertain' if case in {'admitted','saved_no_receipt'} else 'duplicate_terminal'
                duplicate = replay(request,expected)
                check(case+': duplicate receipt retains original identities',duplicate['mutation_admission_id']==admission['admission_id']
                    and duplicate['command_digest']==admission['command_digest'])
                if expected=='duplicate_terminal':
                    check(case+': terminal memory evidence preserved',duplicate['memory_command_results']==receipt['memory_command_results'])
                else:
                    check(case+': uncertainty is not a terminal success',not duplicate['terminal'] and duplicate['status']=='uncertain')
                check(case+': duplicate never dispatches or changes loaded memory',memory()==loaded and
                    ((work/'dispatches.jsonl').read_bytes() if (work/'dispatches.jsonl').exists() else b'')==dispatches)
                conflict_offsets = journal_offsets(work)
                append_bridge_request(work,'UPDATE_PINNED_IMMEDIATE(conflict)',raw=True,client_id=client,request_id='publication')
                conflict = wait_for_command_receipt(work,'publication',client_id=client,offsets=conflict_offsets,timeout_seconds=8)
                check(case+': reused identity with new payload rejects',conflict['status']=='request_conflict' and memory()==loaded)
                stale = command(raw,False)
                check(case+': new request cannot apply pre-restart manifest',stale['memory_command_results'][0]['effect_status']=='not_started'
                    and memory()==loaded)
                if case=='admitted':
                    fresh = command(draft())
                    check(case+': explicit fresh selection can recover after inspection',fresh['memory_command_results'][0]['success']
                        and memory()['stores']['pinned_immediate_actions']==['Operator retained','Derived incoming'])
                check(case+': no native/provider guard touched',not (work/'forbidden-native-input.txt').exists())
                check(case+': saved original remains byte-identical after retries',(work/'tasks.json').read_bytes()==saved_bytes)
                stop()
                cases.append(dict(case=case,admission_id=admission['admission_id'],command_digest=admission['command_digest'],
                    client_id=client,request_id='publication',decision=expected,saved_change=saved_change,
                    before_epoch=before['epoch'],loaded_epoch=loaded['epoch'],saved_sha256=hashlib.sha256(saved_bytes).hexdigest(),
                    retained_id=loaded['ledger']['rows']['pinned_immediate_actions'][0]['entry_id']))
            finally:
                stop(crash=True)
                if evidence_path:
                    Path(evidence_path).write_text(json.dumps(dict(status='incomplete',checks=checks,
                        ownership=ownership,owned_children=children,cases=cases),indent=2),encoding='utf-8')
        proof = dict(status='passed',checks=checks,check_count=len(checks),cases=cases,
            runtime_starts=len(ownership),intentional_crashes=sum(p.get('intentional_crash',False) for p in ownership),
            ownership=ownership,owned_children=children,real_api_calls=0,native_calls=0,fake_provider_calls=0,
            elapsed_seconds=round(time.monotonic()-started,3))
    proof['fixture_removed'] = not root.exists()
    return proof


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evidence', type=Path)
    args = parser.parse_args()
    try:
        proof = run_smoke(args.evidence)
    except Exception as error:
        if args.evidence and args.evidence.exists():
            proof = json.loads(args.evidence.read_text(encoding='utf-8'))
            proof.update(status='failed',error=str(error),fixture_removed=all(
                not Path(p['fixture_path']).exists() for p in proof['ownership']))
            args.evidence.write_text(json.dumps(proof,indent=2),encoding='utf-8')
        raise
    if args.evidence:
        args.evidence.write_text(json.dumps(proof,indent=2),encoding='utf-8')
    print(json.dumps(proof,indent=2))
