"""383 context observations through actual CLI/inbox/main; guarded restart and exact cleanup."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import psutil

from offline_panel_smoke import COPY_FILES, ROOT
from offline_runtime_smoke import CONTRACT_IMPORT_GUARD, CONTRACT_FIXTURE
from aurora_control_plane import append_jsonl_record, journal_offsets, wait_for_command_receipt

MAIN=CONTRACT_IMPORT_GUARD+CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+r'''
import json
from aurora_chat_operator import parse_arguments
runtime.API_KEY='test-synthetic346'
runtime.AUTH_MODE='api_key';runtime.MODEL_TRANSPORT='chat_completions'
runtime.ACTIVE_TEXT_MODEL=runtime.ACTIVE_VISION_MODEL=runtime.ACTIVE_REASONING_MODEL='gpt-6.1-sol'
runtime.pyautogui.position=lambda:SimpleNamespace(x=0,y=0)
runtime.OPERATOR_PASSCODE_REQUIRED=False
runtime.maybe_run_due_inference_turn=lambda *a,**k:False
def provider(packet,token):
    token.check()
    retained='input' in packet['payload']
    record=dict(mode=packet['auth']['mode'],messages=packet['payload'].get('messages',packet['payload'].get('input')))
    if retained:record['previous_response_id']=packet['payload'].get('previous_response_id','')
    with Path('synthetic-requests.jsonl').open('a',encoding='utf-8') as out:
        out.write(json.dumps(record)+'\n')
    if retained:
        data=dict(id='resp_fixture_'+str(len(Path('synthetic-requests.jsonl').read_text().splitlines())),
            model='gpt-6-astra',status='completed',usage={'input_tokens':20},
            output=[dict(type='message',role='assistant',content=[dict(type='output_text',text='Exact scoped reply\n')])])
        return SimpleNamespace(status_code=200,json=lambda:data),packet['auth']['mode'],'fixture348'
    return SimpleNamespace(status_code=200,json=lambda:{'model':'fixture346','choices':[{'message':{'content':'Exact scoped reply\n'}}]}),packet['auth']['mode'],'fixture346'
runtime.perform_model_http_request=provider
original=runtime.chat_workspace_command
def guarded_chat(args,is_user):
    live=parse_arguments(args)['action']=='run'
    if live:runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=True
    try:return original(args,is_user)
    finally:
        if live:runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=False
runtime.command_dispatch['CHAT_WORKSPACE']=guarded_chat
runtime.main()
'''


def run(report_path):
    report_path=Path(report_path).resolve()
    if report_path.exists():raise ValueError('Report already exists.')
    report=dict(status='running',checks=[],processes=[],real_provider_calls=0,native_calls=0,feature='context_preview')
    children=[];work=None;parent=None;counter=0
    def save():report_path.write_text(json.dumps(report,indent=2),encoding='utf-8')
    def check(name,ok):assert ok,name;report['checks'].append(name);save()
    def spawn(argv,label,env=None):
        with (work/(label+'.log')).open('wb') as log:
            p=subprocess.Popen(argv,cwd=work,env=env,stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        row=dict(pid=p.pid,created=psutil.Process(p.pid).create_time(),label=label)
        children.append((p,row));report['processes'].append(row);save();return p
    def same(row):
        try:return psutil.Process(row['pid']).create_time()==row['created']
        except psutil.NoSuchProcess:return False
    def capture_descendants(p,row):
        if same(row):
            row['descendants']=[dict(pid=c.pid,created=c.create_time()) for c in psutil.Process(p.pid).children(recursive=True)]
            save()
    def stop(p,row):
        if p.poll() is not None:return
        capture_descendants(p,row)
        for child in reversed(row.get('descendants',[])):
            if same(child):psutil.Process(child['pid']).terminate()
        if same(row):p.terminate()
        p.wait(timeout=8)
        for child in row.get('descendants',[]):
            if same(child):psutil.Process(child['pid']).wait(timeout=5)
    def cli(action=None,expect=True,raw=None,**fields):
        nonlocal counter
        counter+=1;label='cli-'+str(counter)
        argv=[sys.executable,'-E','-X','utf8',str(ROOT/'aurora_cli.py'),'--root',str(work)]
        if raw is not None:argv+=['command',raw]
        else:
            path=work/(label+'.json');path.write_text(json.dumps(dict(action=action,**fields)),encoding='utf-8')
            argv+=['chats','--request-file',str(path)]
        argv+=['--wait','--json','--timeout','12','--request-id',label]
        proc=spawn(argv,label)
        try:code=proc.wait(timeout=25)
        except BaseException:stop(proc,children[-1][1]);raise
        output=(work/(label+'.log')).read_text(encoding='utf-8')
        try:value=json.loads(output)
        except Exception:raise AssertionError(output[-3500:])
        if expect:assert code==0,(action,value)
        return value
    def action(name,**fields):
        receipt=cli(name,**fields)
        result=receipt['memory_command_results'][0]
        assert result['success'],result
        return result['readback']
    def requests():
        path=work/'synthetic-requests.jsonl'
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    try:
        with tempfile.TemporaryDirectory(prefix='.aurora-context-preview383-',dir=ROOT) as folder:
            parent=Path(folder).resolve();assert parent.parent==ROOT.resolve()
            work=parent/'runtime';work.mkdir();report['root']=str(parent);save()
            try:
                for name in COPY_FILES:shutil.copy2(ROOT/name,work/name)
                (work/'runtime_fixture.py').write_text(MAIN,encoding='utf-8')
                flags=['--offline','--lock-live','--no-ui','--no-live-init','--init-mode','skip','--no-chat-log-echo','--no-smoke-test','--no-sound','--action-mode','none']
                env=dict(os.environ,AURORA_ENABLE_TEXT_INPUT_PROCESS='0',AURORA_AUTH_MODE='api_key',AURORA_PYTHON=sys.executable,PYTHONUNBUFFERED='1')
                for phase in ('first','restart'):
                    process=spawn([sys.executable,'-E','-X','utf8',str(work/'runtime_fixture.py'),*flags],phase,env);owner=children[-1][1]
                    deadline=time.monotonic()+25
                    while time.monotonic()<deadline:
                        try:state=json.loads((work/'aurora_control_panel_state.json').read_text())
                        except (OSError,ValueError):state={}
                        if state.get('processes',{}).get('runtime',{}).get('pid')==process.pid:break
                        if process.poll() is not None:raise AssertionError((work/(phase+'.log')).read_text()[-3500:])
                        time.sleep(.05)
                    else:raise AssertionError('Runtime startup timeout')
                    status=action('status');check(phase+' starts without auto-selected catalog',status['owner_id'] is None)
                    opened=action('open',session_id=status['session_id'],root=str(parent/'catalog'))
                    ids=dict(session_id=opened['session_id'],owner_id=opened['owner_id'])
                    if phase=='first':
                        check('preview capability advertised', 'readonly_context_preview' in opened['capabilities'])
                        a=action('create',**ids,title='Preview A',request_id='create-a')['chat']['chat_id']
                        action('create',**ids,title='Isolated B',request_id='create-b')
                        plan=action('plan',**ids,chat_id=a,request_overrides={'auth.mode':'api_key'})['plan']
                        ctx=action('context',**ids,chat_id=a)
                        saved=action('save_context',**ids,chat_id=a,config=dict(instructions='EXACT_383',references=[dict(label='notes',text='REFERENCE_383')]),version=ctx['version'],request_id='ctx')
                        ref=saved['context']['reference'];identity=dict(client_id='preview383',request_id='first',message_id='first')
                        draft=dict(kind='draft',identity=identity,text='Inspect this draft',plan=plan,context_reference=ref)
                        before=action('history',**ids,chat_id=a,after=0,limit=30)['total_events']
                        shelf=action('context_shelf',**ids,chat_id=a,context_reference=ref,offset=0,limit=2,version=None)
                        page=action('context_shelf',**ids,chat_id=a,context_reference=ref,offset=shelf['next_offset'],limit=2,version=shelf['version'])
                        check('metadata pagination retains exact version',page['version']==shelf['version'] and len(shelf['rows'])+len(page['rows'])==shelf['total_rows'])
                        preview=action('preview_context',**ids,chat_id=a,selection=draft,offset=0,limit=25,version=None)
                        excerpt=action('read_context_preview',**ids,chat_id=a,selection=draft,version=preview['version'],message_index=0,offset=0,limit=6)
                        check('exact bounded assembled excerpt',excerpt['content']=='EXACT_' and excerpt['remaining_characters']==3 and not excerpt['reread_source'])
                        check('preview has logical byte evidence but no wire/token claim',preview['runtime_payload_bytes']>0 and preview['provider_wire_bytes'] is None and preview['token_estimate'] is None)
                        check('observations neither enqueue nor call provider',not requests() and action('inputs',**ids,chat_id=a,offset=0,limit=30)['total']==0)
                        check('observations append no Chat history',action('history',**ids,chat_id=a,after=0,limit=30)['total_events']==before)
                        queued=action('enqueue_context',**ids,chat_id=a,identity=identity,text=draft['text'],plan=plan,context_reference=ref)['receipt']
                        selected=dict(kind='input',entry_id=queued['entry_id'],version=queued['version'])
                        exact=action('preview_context',**ids,chat_id=a,selection=selected,offset=0,limit=25,version=None)
                        check('queued snapshot matches draft assembly',exact['runtime_payload_sha256']==preview['runtime_payload_sha256'] and exact['fifo_eligible'])
                        result=action('run',**ids,chat_id=a,entry_id=queued['entry_id'],version=queued['version'],timeout=3)
                        run_envelope=json.loads((work/'aurora_external_inbox.jsonl').read_text().splitlines()[-1])
                        turn=result['response']['inference_request_id']
                        check('actual main Run matches preview digest',result['context']['request_sha256']==exact['runtime_payload_sha256'] and len(requests())==1)
                        recorded=action('context_request_evidence',**ids,chat_id=a,turn_id=turn)
                        check('recorded evidence is honest about absent body',recorded['phase']=='responded' and not recorded['request_body_recorded'] and recorded['request_body'] is None and not recorded['reconstructed'])
                        duplicate=action('enqueue_context',**ids,chat_id=a,identity=identity,text=draft['text'],plan=plan,context_reference=ref)
                        check('preview never consumes or changes duplicate identity',duplicate['duplicate_suppressed'] and not duplicate['queued_now'])
                        offsets=journal_offsets(work);append_jsonl_record(work/'aurora_external_inbox.jsonl',run_envelope)
                        replay=wait_for_command_receipt(work,run_envelope['request_id'],client_id=run_envelope['client_id'],offsets=offsets,timeout_seconds=10)
                        check('outer Run duplicate remains suppressed',replay.get('duplicate_suppressed') is True and len(requests())==1)
                        rp=action('plan',**ids,chat_id=a,request_overrides={'auth.mode':'api_key','model.transport':'responses','model.text':'gpt-6-astra'})['plan']
                        rd=dict(draft,identity=dict(client_id='preview383',request_id='responses',message_id='responses'),plan=rp)
                        response_preview=action('preview_context',**ids,chat_id=a,selection=rd,offset=0,limit=25,version=None)
                        check('Responses preview never opens provider owner',not response_preview['responses']['owner_exists'] and not response_preview['responses']['wire_previewed'] and len(requests())==1)
                        waiting=action('enqueue_context',**ids,chat_id=a,identity=dict(client_id='preview383',request_id='waiting',message_id='waiting'),text='Remain held after restart',plan=plan,context_reference=ref)['receipt']
                        latest=action('save_context',**ids,chat_id=a,config=dict(instructions='NEW_UNSELECTED',references=[]),version=saved['context']['version'],request_id='later')
                        stale=cli('preview_context',expect=False,**ids,chat_id=a,selection=rd,offset=0,limit=25,version=response_preview['version'])
                        check('changed context rejects stale observation',not stale['memory_command_results'][0]['success'] and len(requests())==1)
                        old_ids=ids.copy();old_preview=preview['version']
                    else:
                        check('restart changes controller and owner scope',ids!=old_ids)
                        inputs=action('inputs',**ids,chat_id=a,offset=0,limit=30)
                        check('restart holds pending without replay',inputs['pending_count']==0 and inputs['entries'][-1]['phase']=='held' and len(requests())==1)
                        held=inputs['entries'][-1]
                        blocked=action('preview_context',**ids,chat_id=a,selection=dict(kind='input',entry_id=held['entry_id'],version=held['version']),offset=0,limit=25,version=None)
                        check('held input preview does not retry',blocked['reason']=='input_not_queued' and not blocked['input_enqueued'] and len(requests())==1)
                        historical=action('context_request_evidence',**ids,chat_id=a,turn_id=turn)
                        check('historical selection survives without reconstructed body',historical['selected_context_reference']==ref and historical['request_body'] is None and not historical['reconstructed'])
                        stale=cli('context_shelf',expect=False,**old_ids,chat_id=a,context_reference=ref,offset=0,limit=25,version=None)
                        check('old owner refused after restart',not stale['memory_command_results'][0]['success'])
                        shelf=action('context_shelf',**ids,chat_id=a,context_reference=ref,offset=0,limit=25,version=None)
                        check('old selected and new available context remain separate',any(r['state']=='available' for r in shelf['rows']) and any(r['state']=='selected' for r in shelf['rows']))
                        check('observation keeps Responses owner absent',not shelf['responses']['owner_exists'] and len(requests())==1)
                    check(phase+' no native/network use',not (work/'forbidden-native-input.txt').exists())
                    capture_descendants(process,owner)
                    cli(raw='SHUTDOWN_RUNTIME()');process.wait(timeout=18)
                    check(phase+' normal shutdown',process.returncode==0)
                from aurora_chat_catalog import ChatCatalog
                with ChatCatalog(parent/'catalog',legacy_root=work,allow_settings=True) as reopened:
                    check('shutdown released selected catalog lease',reopened.list_chats()['total']==2)
                report['synthetic_transport_calls']=len(requests());report['status']='passed'
            finally:
                for proc,row in reversed(children):stop(proc,row)
                for proc,row in children:
                    row.update(exit_code=proc.returncode,stopped=not same(row))
                    for child in row.get('descendants',[]):child['stopped']=not same(child)
                save()
    except BaseException as error:
        report.update(status='failed',error=repr(error));raise
    finally:
        report['fixture_removed']=parent is not None and not parent.exists();save()
    return report


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--report',type=Path,required=True);a=p.parse_args()
    r=run(a.report);print(json.dumps(dict(status=r['status'],checks=len(r['checks']),fixture_removed=r['fixture_removed'])))
