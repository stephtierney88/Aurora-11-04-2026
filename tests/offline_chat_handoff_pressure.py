"""Exercise one explicit lead/reviewer handoff with real catalogs and scripted I/O.

python -B -m tests.offline_chat_handoff_pressure --chats 128 --revisions 480 --report NEW.json
No panel, network, user material, live credentials or automatic resumption.
"""
import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sys
import time

import psutil

from aurora_chat_catalog import MAX_CHATS
from aurora_chat_history import MAX_EVENTS, MAX_BYTES
from aurora_chat_reviewer_handoff import handoff_selection
from aurora_chat_runtime import prepare_plan
from aurora_execution_history import canonical
from tests.offline_chat_pressure import seed
from tests.test_chat_worker_runtime import ReviewerRuntimeTests
from tests import test_chat_reader_runtime as reader


def run(chats, revisions, chars, report_path):
    if not 3<=chats<=MAX_CHATS or not 1<=revisions<=480 or not 1<=chars<=16000:
        raise ValueError('Choose 3–128 Chats, 1–480 prior revisions and 1–16000 reference characters.')
    proc=psutil.Process()
    report=dict(schema='aurora.chat-handoff-pressure.v1',pid=proc.pid,created=proc.create_time(),
                chats=chats,revisions=revisions,chars=chars,stages={},checks=[],status='running')
    with report_path.open('x',encoding='utf8') as f:json.dump(report,f)
    def persist():
        report_path.write_text(json.dumps(report,indent=2)+'\n',encoding='utf8')
    def check(name,condition):
        if not condition:raise AssertionError(name)
        report['checks'].append(name)
    @contextmanager
    def measure(name):
        report['current']=name
        persist()
        wall=time.perf_counter()
        cpu=time.process_time()
        try:yield
        finally:
            report['stages'][name]=dict(wall_s=round(time.perf_counter()-wall,6),cpu_s=round(time.process_time()-cpu,6))
            persist()

    t=ReviewerRuntimeTests()
    def call(action,**args):
        outcome=t.op.call(action,**args)
        if not outcome['success']:
            raise AssertionError(action+' failed with '+outcome.get('error_type','unconfirmed outcome'))
        return outcome['readback']
    def reopen(expected,number):
        old=t.op.service.owner_id
        call('close')
        now=call('open',root=str(t.base.root/'catalog'))
        check('new controller owner after reopen',now['owner_id']!=old)
        t.owner=t.base.catalog=t.op.service.owner
        path=t.owner.root/t.a/'queue'/'chat-input-recovery.json'
        before=path.read_bytes()
        prior=len(t.base.calls)
        with measure('observe_'+number):
            overview=call('recovery_overview',chat_id=t.a,offset=0,limit=25,version=None)
        check(number+' observation preserves both unopened queues with no replay',
              not overview['queue']['input_owner_open'] and not t.owner._inputs and path.read_bytes()==before
              and len(t.base.calls)==prior)
        check(number+' observation links both context receipts, reviewer and inputs',
              overview['counts']==dict(expected,copy_saved=1,handoff_saved=1,saved_context=1,review_result=1))
        check(number+' observation excludes approved and unapproved bodies',
              all(item not in str(overview) for item in ('APPROVED_NOTE','VERIFIED_RESULT','EXCLUDED_PREFIX','Offline revision')))
        t.base.q=t.owner.open_inputs(t.a)
        return t.owner.open_history(t.a)
    def queue(key,context):
        identity=dict(client_id='pressure',request_id=key,message_id=key)
        return t.base.q.enqueue('Operator question '+key,identity=identity,
            plan=prepare_plan(t.rt,t.owner,t.a),context=context)['receipt']

    try:
        with measure('provision'):
            t.setUp()
            t.reply=lambda _:reader.final('EXCLUDED_PREFIX. VERIFIED_RESULT. EXCLUDED_SUFFIX.')
            h=t.owner.open_history(t.a)
            seed(h,revisions,chars)
            old=h.context()
            source=t.save('NEVER_IMPORT_INSTRUCTIONS',[dict(label='Checklist',text='APPROVED_NOTE'),
                          dict(label='Other',text='NEVER_IMPORT_TEXT')],parent=t.b)
            # Leave the last slot for the child Chat.
            for i in range(chats-3):t.owner.create('Other '+str(i),request_id='context-other-'+str(i))
            before=h._load()
            report.update(start_events=len(before['events']),start_bytes=before['bytes'])
            del before
        with measure('freeze_original'):
            frozen=queue('original',old['reference'])
        with measure('copy'):
            page=call('shared_references',chat_id=t.a,source_chat_id=t.b)
            plan=dict(source_chat_id=t.b,source_reference=source['reference'],
                      target_version=page['destination']['version'],include=[0],replace=[])
            scope=dict(chat_id=t.a,copy_plan=plan,request_id='one-copy')
            pv=call('preview_context_copy',**scope)
            check('only explicit source member selected',pv['copy_available'] and pv['excluded']==[1])
            copy_args=dict(scope,review_sha256=pv['review_sha256'])
            copied=call('apply_context_copy',**copy_args)
            check('one reviewed copy without dispatch',not copied['receipt']['duplicate'] and not t.base.calls)
        with measure('reviewer_setup'):
            spec=t.spec(context_reference=copied['reference'])
            created=t.create(spec)
            check('catalog reached requested count including one isolated reviewer',
                  t.owner.list_chats(limit=1)['total']==chats and created['status']=='queued')
        with measure('reviewer_run'):
            accepted=t.run_one(created)
            check('one explicitly requested review',accepted['status']=='accepted_result' and len(t.base.calls)==1)
            packet=canonical(t.base.calls[0]['payload'])
            check('approved material reached reviewer without private source text',
                  b'APPROVED_NOTE' in packet and b'NEVER_IMPORT' not in packet)
        with measure('return_excerpt'):
            result=call('read_reviewer_result',chat_id=t.a,worker_id=accepted['worker_id'],
                        version=accepted['version'],offset=0,limit=2048)
            text='VERIFIED_RESULT'
            part=handoff_selection(result,result['text'].index(text),len(text))
            request=dict(chat_id=t.a,handoff=part,version=accepted['version'])
            preview=call('preview_reviewer_handoff',**request)
            check('answer review remains separate from parent',h.context()['revision']==revisions+1 and preview['save_available'])
            save=dict(request,review_sha256=preview['review_sha256'])
            returned=call('save_reviewer_handoff',**save)
            latest=h.context()
            check('one saved excerpt, unselected answer bytes omitted',
                  latest['revision']==revisions+2 and latest['reference']==returned['reference']
                  and latest['config']['references'][-1]['text']==text and len(t.base.calls)==1)
            check('frozen input unaffected',t.base.q.read(frozen['entry_id'],frozen['version'])['context_reference']==old['reference'])
            report['saved_config_bytes']=len(canonical(latest['config']))
        with measure('first_reopen'):
            h=reopen({'held_on_open':1},'first')
            held=t.base.q.inspect()['entries'][0]
            check('restart holds exact input',held['phase']=='held' and held['entry_id']==frozen['entry_id']
                  and t.base.q.pending()['total']==0 and len(t.base.calls)==1)
            previous=call('apply_context_copy',**copy_args)
            receipt=call('save_reviewer_handoff',**save)
            check('both lost acknowledgements resolve without dispatch or extra saves',
                  previous['receipt']['duplicate'] and previous['reference']==copied['reference']
                  and receipt['receipt']['duplicate'] and receipt['reference']==returned['reference']
                  and h.context()==latest and len(t.base.calls)==1)
            check('exact child result linked after restart',
                  call('reviewer_status',chat_id=t.a,worker_id=accepted['worker_id'])['result_reference']==accepted['result_reference'])
        with measure('explicit_retry'):
            t.rt.perform_model_http_request=t.base.transport
            retry=t.base.q.retry(held['entry_id'],held['version'])
            t.base.run_one(retry)
            old_wire=canonical(t.base.calls[-1]['payload'])
            check('explicit retry used original version only',len(t.base.calls)==2 and b'APPROVED_NOTE' not in old_wire
                  and b'VERIFIED_RESULT' not in old_wire and b'Offline revision' in old_wire)
        with measure('explicit_new_selection'):
            row=queue('new',latest['reference'])
            t.base.run_one(row)
            wire=canonical(t.base.calls[-1]['payload'])
            check('new request uses each approved item exactly once',len(t.base.calls)==3 and wire.count(b'APPROVED_NOTE')==1
                  and wire.count(b'VERIFIED_RESULT')==1 and b'EXCLUDED_' not in wire and b'NEVER_IMPORT' not in wire)
            saved=h.inspect(limit=1)
            head=saved['head_hash']
        with measure('second_reopen'):
            h=reopen({'response_confirmed':2},'second')
            status=call('inspect_reviewer_handoff',chat_id=t.a,handoff=part)
            check('no replay or silent requeue after second reopen',status['save_status']=='confirmed'
                  and status['reference']==returned['reference'] and h.inspect(limit=1)['head_hash']==head
                  and not t.base.q.pending()['total'] and len(t.base.calls)==3)
            final=h._load()
            report.update(end_events=len(final['events']),end_bytes=final['bytes'],
                          event_limit=MAX_EVENTS,byte_limit=MAX_BYTES,scripted_requests=len(t.base.calls))
        report.update(status='passed',current=None)
    except BaseException as error:
        report.update(status='failed',error_type=type(error).__name__)
        raise
    finally:
        report['cleanups_succeeded']=t.doCleanups()
        root=getattr(getattr(t,'base',None),'root',None)
        report['root_removed']=root is not None and not root.exists()
        report['peak_working_set_bytes']=getattr(proc.memory_info(),'peak_wset',None)
        report['source_sha256']={name:hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest()
            for name,module in sorted(sys.modules.items()) if name.startswith('aurora_chat_') and getattr(module,'__file__',None)}
        if not report['cleanups_succeeded'] or not report['root_removed']:report['status']='failed'
        persist()
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report',type=Path,required=True)
    parser.add_argument('--chats',type=int,default=3)
    parser.add_argument('--revisions',type=int,default=2)
    parser.add_argument('--chars',type=int,default=16000)
    args=parser.parse_args()
    def guard(event,args):
        if event in ('socket.connect','socket.bind','socket.getaddrinfo','socket.sendto','subprocess.Popen'):
            raise RuntimeError('External activity is disabled for this synthetic fixture.')
    sys.addaudithook(guard)
    result=run(args.chats,args.revisions,args.chars,args.report)
    print(result['status'],len(result['checks']),result['scripted_requests'])
    sys.exit(0 if result['status']=='passed' else 1)
