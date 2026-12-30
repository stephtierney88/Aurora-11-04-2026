"""Guarded real-main G2 profile, old/rich file and interrupted admission qualification.

No providers or native I/O. Files and process cuts are synthetic and owned.
Rich extension import remains explicit; provider sessions/queues are not restored.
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

CASES = ('completed', 'admitted_update', 'unsaved_update', 'saved_export')
FIXTURE = CONTRACT_IMPORT_GUARD + CONTRACT_FIXTURE.rsplit('runtime.main()', 1)[0] + r'''
import copy
import json
import os
from aurora_horizon_identity import HORIZON_FIELDS
runtime.pyautogui.position=lambda: SimpleNamespace(x=0,y=0)
runtime.display_message=lambda *a,**k:None
runtime.maybe_run_game_focus_recovery=lambda *a,**k:None
case,phase=os.environ['G2_CASE'],os.environ['G2_PHASE']
original_execute=runtime.execute_command_entry

def write_json(name,value):
    path=Path(name);temporary=path.with_suffix('.temporary')
    with temporary.open('w',encoding='utf-8') as f:
        json.dump(value,f,ensure_ascii=False);f.flush();os.fsync(f.fileno())
    os.replace(temporary,path)

def snapshot():
    extension=runtime.agent_state.horizon_extension
    ledger=runtime.agent_state.horizon_identity
    return dict(stores={f:list(getattr(runtime.agent_state,f)) for f in HORIZON_FIELDS.values()},
        ledger=ledger.export() if ledger else None,extension=extension.export() if extension else None,
        hierarchy=copy.deepcopy(runtime.hierarchical_tasks),responses=runtime.RESPONSES_REASONING.snapshot(),
        modes={key:getattr(runtime,key) for key in ['HORIZON_EXTENSION','NEAR_HORIZON_CAPACITY',
            'EXTRA_LONG_HORIZON_CAPACITY','HORIZON_CONTEXT','HORIZON_CONTEXT_ROWS','HORIZON_CONTEXT_CHARS','HORIZON_RESPONSES']})

def barrier(entry,result=None):
    write_json('boundary.json',dict(pid=os.getpid(),case=case,entry=entry,result=result,memory=snapshot()))
    deadline=time.monotonic()+30
    while time.monotonic()<deadline:time.sleep(.02)
    raise AssertionError('Owned parent missed cut point')

def execute(entry):
    target=entry.get('request_id')=='publication' and phase=='producer'
    if target and case=='admitted_update':barrier(entry)
    if entry.get('request_id')=='publication':
        with Path('dispatches.jsonl').open('a',encoding='utf-8') as f:
            f.write(json.dumps(dict(pid=os.getpid(),request_id=entry['request_id']))+'\n')
    result=original_execute(entry)
    if target and case in {'unsaved_update','saved_export'}:barrier(entry,result)
    write_json('snapshot.json',dict(request_id=entry.get('request_id'),memory=snapshot()))
    return result

runtime.execute_command_entry=execute
runtime.main()
'''


def run_smoke(evidence_path=None, cases=CASES):
    sys.path.insert(0,str(ROOT))
    import psutil
    from aurora_control_plane import (append_bridge_request,append_jsonl_record,
        control_plane_paths,journal_offsets,read_jsonl_from,wait_for_command_receipt)
    from aurora_horizon_extension_commands import encode_extension_update
    from aurora_horizon_bundle import read_bundle

    assert cases and all(c in CASES for c in cases)
    started=time.monotonic();deadline=started+300
    checks=[];ownership=[];children=[];case_results=[];process=None
    client='horizon-g2-315'

    def check(name,condition):
        assert condition,name
        checks.append(name)

    with tempfile.TemporaryDirectory(dir=ROOT,prefix='.aurora-g2-restart-') as directory:
        root=Path(directory).resolve();assert root.parent==ROOT.resolve()
        for case in cases:
            work=root/case;work.mkdir()
            for name in COPY_FILES:shutil.copy2(ROOT/name,work/name)
            (work/'fixture.py').write_text(FIXTURE,encoding='utf-8')
            paths=control_plane_paths(work);counter=0

            def read(name):
                try:return json.loads((work/name).read_text(encoding='utf-8-sig'))
                except (OSError,ValueError):return {}

            def until(predicate,label,seconds=20):
                stop_at=min(deadline,time.monotonic()+seconds)
                while time.monotonic()<stop_at:
                    value=predicate()
                    if value:return value
                    if process.poll() is not None:break
                    time.sleep(.03)
                log=(work/f'runtime-{len(ownership)}.log').read_text(encoding='utf-8',errors='replace')
                raise AssertionError(f'{case}: {label}: '+log[-4000:])

            def command(text,success=True,request_id=None):
                nonlocal counter
                counter+=1;offsets=journal_offsets(work)
                request=append_bridge_request(work,text,raw=True,client_id=client,request_id=request_id or f'{case}-{counter}')
                receipt=wait_for_command_receipt(work,request['request_id'],client_id=client,offsets=offsets,
                    timeout_seconds=min(12,max(.1,deadline-time.monotonic())))
                check(case+': '+text.split('(')[0]+' receipt',receipt.get('terminal') and (receipt.get('status')=='processed') is success)
                until(lambda:read('snapshot.json').get('request_id')==request['request_id'],'exact snapshot')
                return receipt

            def view():return command('SHOW_EXTENDED_HORIZONS()')['memory_command_results'][0]['readback']
            def memory():view();return read('snapshot.json')['memory']
            def update(op):return command(encode_extension_update(op,view()['snapshot_version']))
            def export(name):return command('SAVE_HORIZON_BUNDLE('+name+','+view()['snapshot_version']+')')

            def launch(phase):
                nonlocal process
                assert process is None or process.poll() is not None
                (work/'snapshot.json').unlink(missing_ok=True)
                flags=['--offline','--lock-live','--no-ui','--no-live-init','--init-mode','skip',
                    '--no-chat-log-echo','--no-smoke-test','--no-sound','--action-mode','none']
                env=dict(os.environ,AURORA_ENABLE_TEXT_INPUT_PROCESS='0',AURORA_AUTH_MODE='api_key',
                    AURORA_INPUT_RECOVERY='legacy',PYTHONUNBUFFERED='1',AURORA_PYTHON=sys.executable,
                    G2_CASE=case,G2_PHASE=phase,AURORA_HORIZON_EXTENSION='off',AURORA_HORIZON_CONTEXT='legacy',
                    AURORA_HORIZON_RESPONSES='reject',AURORA_HORIZON_CONTEXT_ROWS='5',AURORA_HORIZON_CONTEXT_CHARS='8000')
                with (work/f'runtime-{len(ownership)+1}.log').open('w',encoding='utf-8') as log:
                    process=subprocess.Popen([sys.executable,str(work/'fixture.py'),*flags],cwd=work,env=env,
                        stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                ownership.append(dict(case=case,phase=phase,pid=process.pid,started_at_epoch=psutil.Process(process.pid).create_time(),fixture_path=str(work)))
                def ready():
                    state=read('aurora_control_panel_state.json')
                    if state.get('processes',{}).get('runtime',{}).get('pid')==process.pid and 'horizon_responses' in state.get('modes',{}):return state
                state=until(ready,'fresh main startup')
                check(case+': '+phase+' offline/live locked',not state['modes']['live'] and state['locks']['live'])
                check(case+': '+phase+' explicit startup compatibility defaults',state['modes']['horizon_context']=='legacy' and state['modes']['horizon_responses']=='reject' and state['modes']['horizon_extension']=='off')
                command('SET_HIERARCHY_DISPATCH(advisory); SET_HORIZON_SYNC(preserve)')

            def stop(crash=False):
                if process is None or process.poll() is not None:
                    if process is not None:ownership[-1]['exit_code']=process.returncode
                    return
                parent=psutil.Process(process.pid);assert abs(parent.create_time()-ownership[-1]['started_at_epoch'])<.01
                owned=[dict(pid=p.pid,started_at_epoch=p.create_time()) for p in parent.children(recursive=True)];children.extend(owned)
                if crash:subprocess.run(['taskkill.exe','/PID',str(process.pid),'/T','/F'],capture_output=True,timeout=10,check=True)
                else:append_bridge_request(work,'SHUTDOWN_RUNTIME()',raw=True,client_id='g2-cleanup315')
                process.wait(timeout=12);ownership[-1].update(exit_code=process.returncode,intentional_crash=crash)
                for child in owned:
                    try:
                        p=psutil.Process(child['pid'])
                        if abs(p.create_time()-child['started_at_epoch'])<.01:p.wait(timeout=5)
                    except psutil.NoSuchProcess:pass

            try:
                launch('producer')
                command('SET_HORIZON_PROVENANCE(record); SET_HORIZON_EXTENSION(enabled); SET_GOAL_SAVE_FORMAT(versioned)')
                command('SET_HORIZON_CONTEXT(collapsed); SET_HORIZON_CONTEXT_ROWS(2); SET_HORIZON_CONTEXT_CHARS(4096); SET_HORIZON_RESPONSES(fresh_chain_on_change)')
                command('SET_NEAR_HORIZON_CAPACITY(4); SET_EXTRA_LONG_HORIZON_CAPACITY(6)')
                command('ADD_GOAL("Objective315"); UPDATE_PINNED_IMMEDIATE("Base315"); UPDATE_NOTES("Keep315")')
                goal=command('SHOW_HORIZON_ENTRIES(goals)')['memory_command_results'][0]['readback']['entries'][0]['goal_uid']
                update(dict(kind='append',horizon='near',text='Linked315 café',goal_uid=goal))
                update(dict(kind='append',horizon='extra_long',text='Future315'))
                command('SAVE_PERSONAL_DEFAULTS(); SAVE_TASKS(old.json)');export('baseline-rich.json')
                before=memory();baseline=(work/'baseline-rich.json').read_bytes();old_file=(work/'old.json').read_bytes()
                stale=view()['snapshot_version']
                pending_op=dict(kind='append',horizon='near',text='New315')
                if case=='saved_export':
                    update(pending_op);target='SAVE_HORIZON_BUNDLE(saved-rich.json,'+view()['snapshot_version']+')'
                else:target=encode_extension_update(pending_op,view()['snapshot_version'])
                offsets=journal_offsets(work);request=append_bridge_request(work,target,raw=True,client_id=client,request_id='publication')
                if case!='completed':
                    boundary=until(lambda:read('boundary.json'),'publication boundary')
                    check(case+': cut owns exact request',boundary['pid']==process.pid and boundary['entry']['request_id']=='publication')
                    at_cut=boundary['memory'];stop(crash=True)
                else:
                    receipt=wait_for_command_receipt(work,'publication',client_id=client,offsets=offsets,timeout_seconds=12)
                    check(case+': mutation terminal success',receipt['memory_command_results'][0]['success'])
                    at_cut=memory();export('saved-rich.json');stop()
                rich_name='saved-rich.json' if case in {'completed','saved_export'} else 'baseline-rich.json'
                bundle,digest=read_bundle(work/rich_name);rich_bytes=(work/rich_name).read_bytes()
                check(case+': baseline files preserved',baseline==(work/'baseline-rich.json').read_bytes() and old_file==(work/'old.json').read_bytes())
                check(case+': cut has expected live rows',len(at_cut['extension']['rows']['near'])==(1 if case=='admitted_update' else 2))
                expected_extension=at_cut['extension'] if case in {'completed','saved_export'} else before['extension']
                check(case+': rich file only reflects deliberate save',bundle['extension']==expected_extension)
                admissions=[r for r in read_jsonl_from(paths['mutation_log'])[0] if r.get('client_id')==client and r.get('request_id')=='publication']
                admission=next(r for r in admissions if r['event']=='mutation_admitted')
                check(case+': exact durable admission',admission['command_digest']==hashlib.sha256(target.strip().encode()).hexdigest())
                check(case+': terminal boundary recorded',any(r['event']=='mutation_terminal' for r in admissions)==(case=='completed'))
                dispatches=(work/'dispatches.jsonl').read_bytes() if (work/'dispatches.jsonl').exists() else b''
                launch('consumer');cold=memory()
                check(case+': no automatic task or extension restore',cold['stores']['pinned_immediate_actions']==[] and not cold['extension']['rows']['near'])
                check(case+': no provider chain restored',not cold['responses']['previous_response_id'] and not cold['responses']['horizon_identity'])
                command('APPLY_PERSONAL_DEFAULTS()');restored=memory()
                check(case+': exact seven controls reload',restored['modes']==before['modes'])
                command('LOAD_TASKS(old.json)');old_loaded=memory()
                check(case+': old file restores native stores and ledger',old_loaded['stores']==before['stores'] and old_loaded['ledger']==before['ledger'])
                check(case+': old file does not manufacture extension',not old_loaded['extension']['rows']['near'])
                version=view()['snapshot_version'];command('LOAD_HORIZON_EXTENSION('+rich_name+','+digest+','+version+')')
                loaded=memory()
                check(case+': explicit rich import exact',loaded['extension']==expected_extension)
                check(case+': rich import leaves native stores and ledger',loaded['stores']==old_loaded['stores'] and loaded['ledger']==old_loaded['ledger'])
                command(encode_extension_update(dict(kind='clear',horizon='near'),stale),False)
                check(case+': old source token remains stale',memory()['extension']==loaded['extension'])
                command('LOAD_TASKS(old.json)');check(case+': loading old format preserves populated extension',memory()['extension']==loaded['extension'])
                version=view()['snapshot_version']
                command('LOAD_HORIZON_EXTENSION('+rich_name+','+'0'*64+','+version+')',False)
                check(case+': wrong digest fails without effects',memory()['extension']==loaded['extension'])
                command('SAVE_HORIZON_BUNDLE('+rich_name+','+view()['snapshot_version']+')',False)
                check(case+': create-only failure keeps original bytes',(work/rich_name).read_bytes()==rich_bytes)
                offsets=journal_offsets(work);append_jsonl_record(paths['inbox'],request)
                suppressed=until(lambda:next((r for r in read_jsonl_from(paths['bridge_log'],offsets['bridge_log'])[0] if r.get('event')=='mutation_duplicate_suppressed' and r.get('request_id')=='publication'),None),'duplicate suppression')
                expected='duplicate_terminal' if case=='completed' else 'duplicate_uncertain'
                check(case+': restart duplicate classification',suppressed['admission_status']==expected)
                duplicate=wait_for_command_receipt(work,'publication',client_id=client,offsets=offsets,timeout_seconds=8)
                check(case+': duplicate retains admission identity',duplicate['mutation_admission_id']==admission['admission_id'])
                check(case+': duplicate never redispatches',((work/'dispatches.jsonl').read_bytes() if (work/'dispatches.jsonl').exists() else b'')==dispatches and memory()['extension']==loaded['extension'])
                offsets=journal_offsets(work);append_bridge_request(work,'SET_HORIZON_CONTEXT(full)',raw=True,client_id=client,request_id='publication')
                conflict=wait_for_command_receipt(work,'publication',client_id=client,offsets=offsets,timeout_seconds=8)
                check(case+': payload conflict cannot change policy',conflict['status']=='request_conflict' and memory()['modes']['HORIZON_CONTEXT']=='collapsed')
                check(case+': native/provider guards untouched',not (work/'forbidden-native-input.txt').exists())
                stop();case_results.append(dict(case=case,duplicate=expected,rich_file=rich_name,rich_sha256=digest,extension_rows=len(loaded['extension']['rows']['near']),admission_id=admission['admission_id']))
            finally:
                stop(crash=True)
                if evidence_path:Path(evidence_path).write_text(json.dumps(dict(status='incomplete',checks=checks,ownership=ownership,owned_children=children,cases=case_results),indent=2),encoding='utf-8')
        proof=dict(status='passed',checks=checks,check_count=len(checks),ownership=ownership,owned_children=children,
            cases=case_results,runtime_starts=len(ownership),intentional_crashes=sum(p.get('intentional_crash',False) for p in ownership),
            real_api_calls=0,native_calls=0,elapsed_seconds=round(time.monotonic()-started,3))
    proof['fixture_removed']=not root.exists()
    return proof


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--evidence',type=Path);parser.add_argument('--case',choices=CASES)
    args=parser.parse_args()
    try:proof=run_smoke(args.evidence,(args.case,) if args.case else CASES)
    except Exception as error:
        if args.evidence and args.evidence.exists():
            proof=json.loads(args.evidence.read_text());proof.update(status='failed',error=str(error),fixture_removed=all(not Path(p['fixture_path']).exists() for p in proof['ownership']))
            args.evidence.write_text(json.dumps(proof,indent=2),encoding='utf-8')
        raise
    if args.evidence:args.evidence.write_text(json.dumps(proof,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in proof.items() if k!='checks'},indent=2))
