"""Guarded reviewer controller, real CLI/inbox and restart. Only disposable named roots."""
import argparse
from contextlib import contextmanager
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

sys.path.insert(0,str(ROOT))
from aurora_chat_operator import encode_request
from aurora_chat_worker_material import worker_spec
from aurora_chat_reviewer_handoff import handoff_selection
from aurora_control_plane import append_bridge_request, journal_offsets, wait_for_command_receipt

MAIN = CONTRACT_IMPORT_GUARD + CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0] + r'''
import json
from aurora_chat_operator import parse_arguments
from aurora_chat_reader_lifecycle import FINAL_SCHEMA
runtime.API_KEY='test-synthetic-reviewer'
runtime.AUTH_MODE='api_key'
runtime.MODEL_TRANSPORT='chat_completions'
runtime.ACTIVE_TEXT_MODEL=runtime.ACTIVE_VISION_MODEL=runtime.ACTIVE_REASONING_MODEL='gpt-6.1-sol'
runtime.pyautogui.position=lambda:SimpleNamespace(x=0,y=0)
runtime.OPERATOR_PASSCODE_REQUIRED=False
runtime.maybe_run_due_inference_turn=lambda *a,**k:False
def provider(packet,token):
    token.check()
    messages=packet['payload']['messages']
    route=packet['auth']['mode']
    objective=messages[-1]['content']
    with Path('synthetic-requests.jsonl').open('a',encoding='utf-8') as stream:
        stream.write(json.dumps(dict(route=route,messages=messages))+'\n')
    if 'TW_BLOCK' in objective:
        Path('transport-started').touch()
        deadline=time.monotonic()+25
        while not Path('transport-release').exists() and time.monotonic()<deadline:
            time.sleep(.02)
    answer='Verified selected evidence. ' + ('A'*2210 if 'TW_LONG' in objective else 'Short finding.')
    data=dict(model='synthetic',choices=[dict(message=dict(content=json.dumps(dict(schema=FINAL_SCHEMA,answer=answer))))])
    return SimpleNamespace(status_code=200,json=lambda:data),route,'fixture'
runtime.perform_model_http_request=provider
original=runtime.chat_workspace_command
def guarded_chat(args,is_user):
    action=parse_arguments(args)['action']
    review=action=='run_reviewer' or (action=='run' and Path('scripted-ordinary.enabled').is_file())
    if review:runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=True
    try:return original(args,is_user)
    finally:
        if review:runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=False
runtime.command_dispatch['CHAT_WORKSPACE']=guarded_chat
runtime.main()
'''


def same_process(info):
    try:return abs(psutil.Process(info['pid']).create_time()-info['created'])<.01
    except psutil.NoSuchProcess:return False


class Fixture:
    def __init__(self, root, report, save):
        self.root, self.report, self.save = root, report, save
        self.work = root/'runtime'
        self.work.mkdir()
        self.children = []
        self.serial = 0
        for name in COPY_FILES:
            shutil.copy2(ROOT/name, self.work/name)
        (self.work/'reviewer_fixture.py').write_text(MAIN,encoding='utf-8')

    def spawn(self, label, args):
        env = dict(os.environ, AURORA_ENABLE_TEXT_INPUT_PROCESS='0', AURORA_AUTH_MODE='api_key',
                   AURORA_PYTHON=sys.executable, AURORA_SUPPORT_DISABLED='1')
        for k in ('OPENAI_API_KEY','OPENAI_2023_API_KEY','GH_TOKEN','GITHUB_TOKEN'):
            env.pop(k,None)
        with (self.work/(label+'.log')).open('wb') as log:
            p=subprocess.Popen([sys.executable,'-B','-E','-X','utf8',*args],cwd=self.work,
                env=env,stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        row=dict(label=label,pid=p.pid,created=psutil.Process(p.pid).create_time(),descendants=[])
        self.children.append((p,row))
        self.report['processes'].append(row)
        self.save()
        return p

    def cleanup(self):
        (self.work/'transport-release').touch()
        for p,row in reversed(self.children):
            if p.poll() is None and same_process(row):
                self.track(row)
                if row['label'].startswith('runtime'):
                    append_bridge_request(self.work,'SHUTDOWN_RUNTIME()',raw=True,client_id='tw-cleanup')
                    try:p.wait(timeout=12)
                    except subprocess.TimeoutExpired:pass
                if p.poll() is None and same_process(row):
                    for child in reversed(row['descendants']):
                        if same_process(child):psutil.Process(child['pid']).terminate()
                    p.terminate()
                    p.wait(timeout=8)
            row.update(exit_code=p.poll(),stopped=not same_process(row))
            for child in row['descendants']:
                if same_process(child):
                    proc=psutil.Process(child['pid'])
                    try:proc.wait(timeout=4)
                    except psutil.TimeoutExpired:
                        if same_process(child):proc.terminate();proc.wait(timeout=5)
                child['stopped']=not same_process(child)
        self.save()

    def track(self,row):
        if same_process(row):
            for p in psutil.Process(row['pid']).children(recursive=True):
                info=dict(pid=p.pid,created=p.create_time())
                if info not in row['descendants']:row['descendants'].append(info)
            self.save()

    def check(self, name, ok):
        if not ok:raise AssertionError(name)
        self.report['checks'].append(name)
        self.save()

    def start(self, label):
        self.process=self.spawn('runtime-'+label,[str(self.work/'reviewer_fixture.py'),'--offline','--lock-live',
              '--no-ui','--no-live-init','--init-mode','skip','--no-chat-log-echo','--no-smoke-test',
              '--no-sound','--action-mode','none'])
        self.runtime_info=self.children[-1][1]
        deadline=time.monotonic()+45
        while time.monotonic()<deadline:
            try:state=json.loads((self.work/'aurora_control_panel_state.json').read_bytes())
            except (OSError,ValueError):state={}
            if state.get('processes',{}).get('runtime',{}).get('pid')==self.process.pid:break
            if self.process.poll() is not None:raise AssertionError((self.work/('runtime-'+label+'.log')).read_text(errors='replace')[-1000:])
            time.sleep(.05)
        else:raise AssertionError('Runtime readiness timeout')
        self.track(self.runtime_info)
        status=self.call('status')
        self.check(label+' starts without reopening a catalog',status['owner_id'] is None)
        state=self.call('open',session_id=status['session_id'],root=str(self.root/'catalog'))
        self.ids={k:state[k] for k in ('session_id','owner_id')}
        self.check(label+' supports explicit reviewer Run','temporary_reviewer_run' in state['capabilities'])

    def shutdown(self):
        self.track(self.runtime_info)
        append_bridge_request(self.work,'SHUTDOWN_RUNTIME()',raw=True,client_id='tw-shutdown')
        self.process.wait(timeout=30)
        self.check('Normal guarded runtime shutdown',self.process.returncode==0)
        self.check('No native or network guard trip',not (self.work/'forbidden-native-input.txt').exists())

    def begin(self, action, **fields):
        self.serial+=1
        offsets=journal_offsets(self.work)
        req=append_bridge_request(self.work,encode_request(action,**fields),raw=True,client_id='tw-fixture',
                                  request_id='tw-op-'+str(self.serial))
        return req,offsets

    def finish(self, ticket, *, success=True):
        req,offsets=ticket
        receipt=wait_for_command_receipt(self.work,req['request_id'],client_id=req['client_id'],
                                         offsets=offsets,timeout_seconds=45)
        result=[r for r in receipt.get('memory_command_results',[]) if r.get('command')=='CHAT_WORKSPACE']
        if len(result)!=1 or result[0]['success']!=success:
            raise AssertionError((req['request_id'],str(receipt)[-1000:]))
        return result[0].get('readback',{})

    def call(self, action, *, success=True, **fields):
        return self.finish(self.begin(action,**fields),success=success)

    def cli(self, action, **kw):
        self.serial+=1
        name='cli-'+str(self.serial)
        path=self.work/(name+'.json')
        path.write_bytes(json.dumps(dict(action=action,**kw)).encode())
        cli=self.spawn(name,[str(ROOT/'aurora_cli.py'),'--root',str(self.work),'chats','--request-file',str(path),
                             '--wait','--json','--timeout','35','--request-id',name])
        cli.wait(timeout=50)
        text=(self.work/(name+'.log')).read_text('utf8')
        if cli.returncode:raise AssertionError(text[-700:])
        data=json.loads(text)['memory_command_results'][0]
        if not data['success']:raise AssertionError(data.get('reason'))
        return data['readback']

    def packets(self):
        path=self.work/'synthetic-requests.jsonl'
        return [json.loads(line) for line in path.read_text('utf8').splitlines()] if path.exists() else []


@contextmanager
def fixture(report_path):
    report_path=Path(report_path).resolve()
    if report_path.exists():raise ValueError('Choose a fresh receipt path.')
    report=dict(status='running',checks=[],processes=[],real_provider_calls=0,native_calls=0)
    def save():report_path.write_text(json.dumps(report,indent=2),encoding='utf8')
    root=None
    try:
        with tempfile.TemporaryDirectory(prefix='.aurora-tw-',dir=ROOT) as folder:
            root=Path(folder).resolve()
            if root.parent!=ROOT.resolve():raise AssertionError('Unexpected fixture parent')
            report['root']=str(root)
            save()
            f=Fixture(root,report,save)
            try:
                yield f
                report['synthetic_transport_calls']=len(f.packets())
            finally:
                f.cleanup()
                if any(not p['stopped'] or any(not c['stopped'] for c in p['descendants']) for p in report['processes']):
                    raise AssertionError('Owned fixture process still active')
            report['status']='passed'
    except BaseException as exc:
        report.update(status='failed',error_type=type(exc).__name__)
        raise
    finally:
        report['fixture_removed']=root is not None and not root.exists()
        save()
    print(json.dumps(dict(status=report['status'],checks=len(report['checks']),removed=report['fixture_removed'])))


def run(report_path):
    with fixture(report_path) as f:
        f.start('first')
        a,b=[f.call('create',**f.ids,title='Parent '+key,request_id=key)['chat']['chat_id'] for key in ('a','b')]
        parent=dict(f.ids,chat_id=a)
        before=f.call('context',**parent)
        saved=f.call('save_context',**parent,config=dict(instructions='TW_SELECTED',references=[]),
                     request_id='ctx',version=before['version'])['context']
        spec=worker_spec(client_id='fixture',request_id='one',objective='TW_LONG',context_reference=saved['reference'])
        preview=f.cli('preview_reviewer',**parent,spec=spec)
        options=dict(parent,spec=spec,review_sha256=preview['review_sha256'])
        row=f.call('create_reviewer',**options)
        duplicate=f.call('create_reviewer',**options)
        f.check('Duplicate Create returns same child, no provider call',row['status']=='queued' and duplicate['duplicate_suppressed']
                and row['child_id']==duplicate['child_id'] and not f.packets())
        f.call('run_reader',**f.ids,chat_id=row['child_id'],entry_id=row['entry_id'],version=row['input_version'],timeout=3,success=False)
        f.check('Generic reader cannot claim managed input',not f.packets())
        target=dict(parent,worker_id=row['worker_id'])
        done=f.call('run_reviewer',**target,version=row['version'],timeout=8)
        f.check('API acceptance and exact child reference',done['status']=='accepted_result'
                and done['result_reference']['child_id']==row['child_id'])
        packet=f.packets()[0]
        f.check('Only approved context reaches synthetic API',packet['route']=='api_key' and 'TW_SELECTED' in str(packet))
        reply=f.cli('read_reviewer_result',**target,version=done['version'],offset=2048,limit=32)
        f.check('CLI reads a bounded original without parent injection',len(reply['text'])==32 and not reply['parent_injection'])
        selection=handoff_selection(reply)
        approval=f.cli('preview_reviewer_handoff',**parent,handoff=selection,version=done['version'])
        handoff=dict(chat_id=a,handoff=selection,version=done['version'],review_sha256=approval['review_sha256'])
        # Deliberately leave both write receipts unread. A separate status read
        # establishes publication before closing the first runtime.
        f.begin('save_reviewer_handoff',**f.ids,**handoff)
        updated=f.call('context',**parent)
        f.check('Only the reviewed answer excerpt is now in the parent',updated['revision']==2
                and updated['config']['instructions']=='TW_SELECTED'
                and [v['text'] for v in updated['config']['references']]==[reply['text']])
        second=dict(f.ids,chat_id=b)
        pair=f.call('shared_references',**second,source_chat_id=a)
        copy=dict(chat_id=b,request_id='explicit-copy',copy_plan=dict(source_chat_id=a,source_reference=updated['reference'],
            target_version=pair['destination']['version'],include=[0],replace=[]))
        proposal=f.cli('preview_context_copy',**f.ids,**copy)
        copy['review_sha256']=proposal['review_sha256']
        f.begin('apply_context_copy',**f.ids,**copy)
        copied=f.call('context',**second)
        f.check('Reviewed copy changed only reference data with no automatic model call',
                copied['revision']==1 and not copied['config']['instructions']
                and copied['config']['references']==updated['config']['references'] and len(f.packets())==1)
        spec=worker_spec(client_id='fixture',request_id='two',objective='TW_BLOCK',overrides={'auth.mode':'openai_chatgpt'})
        review=f.call('preview_reviewer',**second,spec=spec)
        held=f.call('create_reviewer',**second,spec=spec,review_sha256=review['review_sha256'])
        f.shutdown()
        f.start('restart')
        f.call('reviewer_status',**target,success=False)
        queue=f.root/'catalog'/held['child_id']/'queue'/'chat-input-recovery.json'
        before=queue.read_bytes()
        overview=f.cli('recovery_overview',**f.ids,chat_id=b,offset=0,limit=25,version=None)
        f.check('Restart overview reads setup and copy without opening the queued child',
                overview['counts']==dict(copy_saved=1,saved_context=1,review_ready=1)
                and not overview['child_queues_opened'] and not overview['queue']['input_owner_open']
                and before==queue.read_bytes() and len(f.packets())==1)
        after=f.call('reviewer_status',**f.ids,chat_id=a,worker_id=row['worker_id'])
        f.check('Restart retains accepted reference and rejects old owner',after['result_reference']==done['result_reference'])
        f.call('save_reviewer_handoff',**parent,handoff=selection,version=done['version'],
               review_sha256=approval['review_sha256'],success=False)
        handoff_status=f.cli('inspect_reviewer_handoff',**f.ids,chat_id=a,handoff=selection)
        copy_status=f.cli('inspect_context_copy',**f.ids,**copy)
        f.check('Fresh CLI reads resolve both unconsumed receipts after restart',
                handoff_status['reference']==updated['reference'] and copy_status['reference']==copied['reference'])
        handoff_again=f.call('save_reviewer_handoff',**f.ids,**handoff)
        copy_again=f.call('apply_context_copy',**f.ids,**copy)
        f.check('Duplicate handoff and copy after restart retain exact versions without replay',
                handoff_again['receipt']['duplicate'] and copy_again['receipt']['duplicate']
                and f.call('context',**f.ids,chat_id=a)==updated and f.call('context',**f.ids,chat_id=b)==copied
                and len(f.packets())==1)
        other=dict(f.ids,chat_id=b,worker_id=held['worker_id'])
        view=f.call('reviewer_status',**other)
        f.check('Restart restores held evidence only',view['status']=='held' and len(f.packets())==1)
        again=f.call('requeue_reviewer',**other,version=view['version'])
        f.check('Explicit requeue retains original identity and expiry',again['entry_id']==held['entry_id']
                and again['expires_at']==held['expires_at'] and again['attempt']==2)
        pending=f.begin('run_reviewer',**other,version=again['version'],timeout=15)
        deadline=time.monotonic()+20
        while not (f.work/'transport-started').exists() and time.monotonic()<deadline:time.sleep(.03)
        f.check('Subscription override has no hidden parent material',len(f.packets())==2 and
                f.packets()[1]['route']=='openai_chatgpt' and 'TW_SELECTED' not in str(f.packets()[1])
                and reply['text'] not in str(f.packets()[1]['messages']))
        try:
            stop=f.call('stop_reviewer',**other,version=again['version'])
            f.check('Matched Stop during request',stop['cancellation_sent'] and not stop['remote_cancellation_confirmed'])
            stopped=f.finish(pending,success=False)
            f.check('Draining remains visible',stopped['status']=='draining' and not stopped['result_reference'])
        finally:
            (f.work/'transport-release').touch()
        deadline=time.monotonic()+12
        while time.monotonic()<deadline:
            final=f.call('reviewer_status',**other)
            if not final['draining']:break
        f.check('Late output ignored and no rerun allowed',final['status']=='cancelled'
                and not final['result_reference'] and not final['can_requeue'])
        closed=f.call('close_reviewer',**other,version=final['version'])
        f.check('Logical close keeps identity',closed['status']=='closed' and closed['entry_id']==held['entry_id'])
        f.shutdown()
        from aurora_chat_catalog import ChatCatalog
        with ChatCatalog(f.root/'catalog',legacy_root=f.work,allow_settings=True) as owner:
            f.check('Lease released and both children retained',owner.list_chats()['total']==4)
        f.check('Exactly two explicit synthetic requests across restart',len(f.packets())==2)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--report',required=True,type=Path)
    run(parser.parse_args().report)
