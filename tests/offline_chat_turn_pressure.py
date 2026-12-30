"""Grow a two-Chat catalog one real ordinary turn at a time using scripted transport.

python -B -m tests.offline_chat_turn_pressure --report NEW.json
No direct seeding, live credentials, GUI, external service, sub-process or user material.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import psutil

from aurora_chat_history import MAX_EVENTS
from aurora_chat_runtime import MAX_REQUEST_BYTES, RequestPreparationBlocked
from aurora_execution_history import canonical
from tests.test_chat_operator import OperatorTests


def question(i):
    return f'Question {i:03} · ' + 'u'*2700


def answer(i):
    return f'Answer {i:03} · ' + 'a'*3090


def run(turns, destination):
    if not 1<=turns<=85:raise ValueError('Choose 1 through 85 complete turns.')
    owner=psutil.Process()
    report=dict(schema='aurora.chat-turn-pressure.v1',status='running',turns=turns,
        pid=owner.pid,created=owner.create_time(),samples=[],reopens=[],limits=[],
        event_limit=MAX_EVENTS,request_limit=MAX_REQUEST_BYTES,source_sha256={})
    with destination.open('x',encoding='utf8') as output:json.dump(report,output)

    def save():
        destination.write_text(json.dumps(report,indent=2)+'\n',encoding='utf8')

    op=OperatorTests()
    expected=[]
    requests=[]
    entries={}
    def transport(packet,token):
        token.check()
        index=len(requests)+1
        expected.append(dict(role='user',content=question(index)))
        if packet['payload']['messages']!=expected:
            raise AssertionError('Lost, repeated, reordered or implicitly attached context.')
        size=len(canonical(packet['payload']))
        assert size<=MAX_REQUEST_BYTES
        requests.append(size)
        expected.append(dict(role='assistant',content=answer(index)))
        body=dict(model='synthetic',choices=[dict(message=dict(content=answer(index)))])
        return SimpleNamespace(status_code=200,json=lambda:body),packet['auth']['mode'],'offline'

    def call(action,**fields):
        outcome=op.call(action,**fields)
        if not outcome['success']:raise AssertionError((action,outcome.get('error_type')))
        return outcome['readback']

    def reopen(count):
        before=len(requests)
        queue_path=t.q.path
        raw=queue_path.read_bytes()
        old=op.service.owner_id
        call('close')
        now=call('open',root=str(t.root/'catalog'))
        assert now['owner_id']!=old
        t.catalog=op.service.owner
        cursor=0;version=None;rows=[];times=[]
        while cursor is not None:
            start=time.perf_counter()
            page=call('recovery_overview',chat_id=t.a,version=version,offset=cursor,limit=20)
            times.append(round(time.perf_counter()-start,6))
            assert not page['queue']['input_owner_open'] and not t.catalog._inputs
            assert page['counts']['response_confirmed']==count and page['counts']['saved_context']==1
            assert page['history']['events']==2+count*6 and len(canonical(page))<=32768
            assert version in (None,page['version'])
            rows.extend(page['rows'])
            version=page['version'];cursor=page['next_offset']
        assert len(rows)==page['total_rows'] and raw==queue_path.read_bytes()
        asserted={r['entry_id']:r for r in rows if r['status']=='response_confirmed'}
        assert set(asserted)==set(entries) and len(asserted)==count
        assert all(v['history_link']['kind']=='chat_response_original' for v in asserted.values())
        locates=[]
        for i in sorted({1,count}):
            row=next(r for entry,r in asserted.items() if entries[entry]==i)
            link=row['history_link']
            after=(link['sequence']-1)//30*30
            start=time.perf_counter()
            one=call('history',chat_id=t.a,after=after,limit=30)
            observed=one['entries'][link['sequence']-1-after]
            assert all(observed[k]==v for k,v in link.items())
            assert 'Answer ' not in str(one)
            text=''
            for offset in (0,2048):
                part=call('read_original',chat_id=t.a,**row['original'],offset=offset,limit=2048)
                text+=part['text']
            assert text==answer(i)
            locates.append(dict(turn=i,sequence=link['sequence'],metadata_and_two_reads_s=round(time.perf_counter()-start,6)))
        assert raw==queue_path.read_bytes() and not t.catalog._inputs
        t.q=t.catalog.open_inputs(t.a)
        assert t.q.pending()['total']==0
        for i in sorted({1,count}):
            repeated=t.enqueue(request='turn-'+str(i),text=question(i))[0]
            assert repeated['action']=='duplicate' and repeated['phase']=='responded'
        assert t.q.pending()['total']==0 and len(requests)==before
        report['reopens'].append(dict(turn=count,events=page['history']['events'],bytes=page['history']['payload_bytes'],
            queue_bytes=len(raw),pages=len(times),overview_page_seconds=times,locations=locates,
            cold_queue_unchanged=True,duplicate_entries_suppressed=len(locates)))
        save()

    def blocked(text,reason):
        prior=len(requests)
        row=t.enqueue(request='refuse-'+reason,text=text)[0]
        h=t.catalog.open_history(t.a)
        head=h.inspect(limit=1)['head_hash']
        try:t.run_one(row)
        except RequestPreparationBlocked as error:assert error.reason==reason
        else:raise AssertionError('Expected a visible preparation limit.')
        assert len(requests)==prior and h.inspect(limit=1)['head_hash']==head
        waiting=t.q.pending()['entries'][0]
        assert waiting['entry_id']==row['entry_id'] and waiting['version']==row['version']
        t.q.cancel(waiting['entry_id'],waiting['version'])
        assert not t.q.pending()['total']
        report['limits'].append(dict(reason=reason,after=prior,history_unchanged=True,queued_until_explicit_cancel=True))

    try:
        op.setUp()
        t=op.base
        t.runtime.perform_model_http_request=transport
        h=t.catalog.open_history(t.a)
        h.save_context(dict(instructions='NEVER_SELECT_THIS',references=[]),
                       expected_version=h.context()['version'],request_id='one-saved-snapshot')
        for i in range(1,turns+1):
            if i==84:blocked('x'*52000,'request_bytes_limit')
            begin=time.perf_counter()
            row=t.enqueue(request='turn-'+str(i),text=question(i))[0]
            queued=time.perf_counter()
            result=t.run_one(row)
            end=time.perf_counter()
            assert len(requests)==i and result['input']['phase']=='responded'
            assert len(result['context']['sources'])==2*(i-1)
            entries[row['entry_id']]=i
            report['samples'].append(dict(turn=i,enqueue_s=round(queued-begin,6),run_s=round(end-queued,6),
                  messages=2*i-1,request_bytes=requests[-1],peak_bytes=owner.memory_info().peak_wset))
            if i in (8,40,turns):reopen(i)
            if i%5==0:save()
        if turns==85:
            assert report['reopens'][-1]['events']==MAX_EVENTS
            blocked('One more turn','history_capacity')
        report.update(status='passed',exact_messages_verified=True,user_data=False)
    except BaseException as exc:
        report.update(status='failed',error_type=type(exc).__name__)
        raise
    finally:
        report['scripted_calls']=len(requests)
        report['cleanups_succeeded']=op.doCleanups()
        root=getattr(getattr(op,'base',None),'root',None)
        report['root_removed']=bool(root and not root.exists())
        report['source_sha256']={name:hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest()
            for name,module in sorted(sys.modules.items()) if name.startswith('aurora_chat_') and getattr(module,'__file__',None)}
        if not (report['cleanups_succeeded'] and report['root_removed']):report['status']='failed'
        save()
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report',type=Path,required=True)
    parser.add_argument('--turns',type=int,default=85)
    args=parser.parse_args()
    if not __debug__:raise SystemExit('The check requires Python assertions.')
    def guard(event,args):
        if event in ('socket.connect','socket.bind','socket.getaddrinfo','socket.sendto','subprocess.Popen'):
            raise RuntimeError('External activity disabled for this fixture.')
    sys.addaudithook(guard)
    report=run(args.turns,args.report)
    print(report['status'],len(report['samples']),report['scripted_calls'])
    sys.exit(0 if report['status']=='passed' else 1)
