"""Two ordinary Chats, one exact shelf transfer and a controlled interrupted follow-up.

Only generated text enters the guarded offline provider. Run with --report NEW.json.
"""
import argparse
import hashlib
import json
from pathlib import Path

from offline_chat_interrupted import interrupt_fixture
from offline_temporary_reviewers import fixture
from aurora_chat_recovery_overview import owner_target
from aurora_control_plane import append_jsonl_record, journal_offsets, wait_for_command_receipt


BRIEF = "Lantern night · update 07\nThe blue hall opens Friday at 18:30. Doors face east."
OLD = "Lantern night · draft 03\nThe blue hall opens Thursday at 18:00."
LOCAL = "Quote the approved schedule and its revision."
PRIVATE = "STAFF_ONLY_416"
DONOR = "SENDER_RULE_416"
QUESTION = "When does the blue hall open?"
LATER = "Unpublished draft 08. The hall may open on Saturday."


def run(report_path):
    with fixture(report_path) as f:
        (f.work/'scripted-ordinary.enabled').touch()
        f.start('evidence')
        source, dest = [f.call('create',**f.ids,title=title,request_id=name)['chat']['chat_id']
                        for title,name in [('Program desk','desk'),('Guest guide','guide')]]
        def scope(chat):
            return dict(f.ids,chat_id=chat)
        def save(chat,text,identity):
            now=f.call('context',**scope(chat))
            items=[dict(label='Opening time',text=text)]
            if chat==source:
                items.extend([dict(label='Staff channel',text=PRIVATE),
                              dict(label='Transit',text='OPTIONAL_TRAM_416')])
            return f.call('save_context',**scope(chat),version=now['version'],request_id=identity,
                          config=dict(instructions=DONOR if chat==source else LOCAL,references=items))['context']
        a=save(source,BRIEF,'brief-07')
        b=save(dest,OLD,'guide-03')
        def pin(i,priority,excluded=False):
            return dict(source_chat_id=source,source_reference=a['reference'],reference_index=i,
                        priority=priority,exclude=[dest] if excluded else [])
        plan=dict(shelf_id=None,expected_version=None,withdraw=False,name='Lantern night',
                  members=[dest],items=[pin(0,8),pin(1,9,True),pin(2,2)])
        publish=dict(chat_id=source,request_id='desk-share',shelf_plan=plan)
        preview=f.call('preview_project_shelf',**f.ids,**publish)
        publish['review_sha256']=preview['review_sha256']
        f.check('A review alone grants no access',
                not f.call('project_shelves',**scope(dest),offset=0,limit=12,version=None)['total'])
        f.call('save_project_shelf',**f.ids,**publish)
        shelf=dict(shelf_id=preview['shelf_id'],version=preview['version'])
        page=f.call('project_shelf',**scope(dest),**shelf)
        f.check('Guest guide sees two labels, one exclusion and no bodies',
                [r['index'] for r in page['items']]==[0,2] and page['excluded_count']==1
                and page['items'][0]['local_matches']==[0]
                and not any(t in str(page) for t in ('Staff channel',PRIVATE,DONOR,'18:30','OPTIONAL_TRAM_416')))
        def read(index,offset,count,*,local=False,success=True):
            ref=b if local else a
            return f.call('read_project_reference',**scope(dest),**shelf,side='destination' if local else 'source',
                          context_reference=ref['reference'],reference_index=index,offset=offset,limit=count,
                          success=success)
        read(1,0,24,success=False)
        excerpt=read(0,0,25)
        second=read(0,excerpt['next_offset'],64)
        assembled=excerpt['text']+second['text']
        f.check('Two bounded original reads reconstruct the exact published text',
                assembled==BRIEF and excerpt['next_offset']==25 and second['next_offset'] is None
                and excerpt['reference']==second['reference']==a['reference'])
        f.check('Local and remote originals expose the conflict before any mutation',
                read(0,0,80,local=True)['text']==OLD and f.call('context',**scope(dest))==b and not f.packets())

        adopt=dict(shelf_id=shelf['shelf_id'],shelf_version=shelf['version'],target_version=b['version'],
                   include=[0],replace=[])
        copy=dict(chat_id=dest,request_id='adopt-07',project_copy_plan=adopt)
        conflict=f.call('preview_project_copy',**f.ids,**copy)
        f.check('Same label blocks replacement until separately selected',
                conflict['issues']==['label_conflict'] and not conflict['copy_available'])
        f.call('preview_project_copy',**f.ids,**dict(copy,project_copy_plan=dict(adopt,include=[1])),success=False)
        adopt['replace']=[0]
        approval=f.cli('preview_project_copy',**f.ids,**copy)
        copy['review_sha256']=approval['review_sha256']
        f.call('apply_project_copy',**f.ids,**dict(copy,review_sha256=conflict['review_sha256']),success=False)
        f.check('The rejected approval leaves the old saved time intact',f.call('context',**scope(dest))==b)
        # Abandon the successful response. The inspector must locate the original commit.
        f.begin('apply_project_copy',**f.ids,**copy)
        adopted=f.call('context',**scope(dest))
        recovered=f.call('inspect_project_copy',**f.ids,**copy)
        f.check('The missing reply resolves to one copy without selection or a send',
                adopted['revision']==2 and recovered['reference']==adopted['reference']
                and not recovered['selected_for_send'] and not recovered['queue_changed']
                and adopted['config']==dict(instructions=LOCAL,references=[dict(label='Opening time',text=BRIEF)])
                and not f.packets())
        route=f.call('plan',**scope(dest),request_overrides={})['plan']
        draft=dict(kind='draft',identity=dict(client_id='walkthrough',request_id='ask-07',message_id='ask-07'),
                   text=QUESTION,plan=route,context_reference=None)
        def observation(selection):
            return f.call('preview_context',**scope(dest),selection=selection,offset=0,limit=25,version=None)
        off=observation(draft)
        f.check('A saved copy stays outside the default unselected draft',
                off['selection_mode']=='opt_out' and off['message_count']==1
                and not any(row['kind']=='reference' for row in off['rows']))
        draft['context_reference']=adopted['reference']
        on=observation(draft)
        row,=[r for r in on['rows'] if r['kind']=='reference']
        lineage=row['copied_from']
        f.check('Selected preview identifies the exact Chat, source revision and shelf pin',
                lineage['chat_id']==source and lineage['reference']==a['reference']
                and lineage['reference_index']==lineage['shelf_index']==0
                and lineage['shelf_id']==shelf['shelf_id'] and lineage['shelf_version']==shelf['version']
                and lineage['action']=='replace' and row['state']=='included' and not f.packets())
        shown=f.call('read_context_preview',**scope(dest),selection=draft,version=on['version'],
                     message_index=row['message_indexes'][0],offset=0,limit=2048)
        f.check('Preview contains the approved original framed as reference data',
                json.loads(shown['content'].split('\n',1)[1])['text']==BRIEF
                and shown['role']=='user' and not shown['reread_source'] and not shown['provider_called'])
        request={k:v for k,v in draft.items() if k!='kind'}
        entry=f.call('enqueue_context',**scope(dest),**request)['receipt']
        def exact(e):
            return dict(entry_id=e['entry_id'],version=e['version'])
        queued=observation(dict(kind='input',**exact(entry)))
        f.check('Queue freezes the same approved digest, with no provider dispatch',
                queued['runtime_payload_sha256']==on['runtime_payload_sha256']!=off['runtime_payload_sha256']
                and queued['fifo_eligible'] and not f.packets())

        save(source,LATER,'brief-08')
        stale=f.call('project_shelf',**scope(dest),**shelf)
        read(0,0,24,success=False)
        f.check('A newer source makes the pin stale and never substitutes a new time',
                stale['items'][0]['status']=='source_changed' and 'Saturday' not in str(stale))
        withdraw=dict(chat_id=source,request_id='closed',shelf_plan=dict(plan,shelf_id=shelf['shelf_id'],
                      expected_version=shelf['version'],members=[],items=[],withdraw=True))
        withdraw['review_sha256']=f.call('preview_project_shelf',**f.ids,**withdraw)['review_sha256']
        f.call('save_project_shelf',**f.ids,**withdraw)
        read(0,0,24,success=False)
        frozen=observation(dict(kind='input',**exact(entry)))
        f.check('Withdrawal blocks new reads but does not rewrite an approved queued copy',
                frozen['runtime_payload_sha256']==on['runtime_payload_sha256'] and not f.packets())
        result=f.call('run',**scope(dest),**exact(entry),timeout=12)
        envelope=json.loads((f.work/'aurora_external_inbox.jsonl').read_text('utf8').splitlines()[-1])
        messages=f.packets()[0]['messages']
        text='\n'.join(v['content']for v in messages)
        f.check('One explicit Run delivers the reviewed request to the guarded transport',
                len(f.packets())==1 and len(messages)==3 and messages[0]==dict(role='system',content=LOCAL)
                and messages[1]==dict(role='user',content=shown['content'])
                and messages[-1]==dict(role='user',content=QUESTION)
                and not any(t in text for t in (PRIVATE,DONOR,'Thursday','Saturday','OPTIONAL_TRAM_416'))
                and result['context']['request_sha256']==on['runtime_payload_sha256'])
        turn=result['response']['inference_request_id']
        evidence=f.call('context_request_evidence',**scope(dest),turn_id=turn)
        f.check('Recorded delivery references the selected copy and admits the missing wire body',
                evidence['phase']=='responded' and evidence['selected_context_reference']==adopted['reference']
                and not evidence['request_body_recorded'] and evidence['request_body'] is None
                and not evidence['reconstructed'] and not evidence['remote_receipt_established'])
        offsets=journal_offsets(f.work)
        append_jsonl_record(f.work/'aurora_external_inbox.jsonl',envelope)
        replay=wait_for_command_receipt(f.work,envelope['request_id'],client_id=envelope['client_id'],
                                        offsets=offsets,timeout_seconds=15)
        f.check('Replaying the outer Run envelope does not send twice',
                replay.get('duplicate_suppressed') and len(f.packets())==1)
        # Independent interruption after a second, deliberate request was sent to the fake provider.
        waiting=dict(identity=dict(client_id='walkthrough',request_id='ask-08',message_id='ask-08'),
                     text='TW_BLOCK Confirm the direction of the entrance.',plan=route)
        pending=f.call('enqueue',**scope(dest),**waiting)['receipt']
        f.begin('run',**scope(dest),**exact(pending),timeout=30)
        interrupt_fixture(f,2)
        f.start('recovery')
        cold=f.call('recovery_overview',**scope(dest),version=None,offset=0,limit=25)
        selected=next(x for x in cold['rows'] if x.get('entry_id')==pending['entry_id'])
        f.check('Cold inventory leaves the queue closed and separates a response from uncertainty',
                not cold['queue']['input_owner_open'] and cold['counts']['response_confirmed']==1
                and cold['counts']['uncertain_on_open']==1 and len(f.packets())==2)
        opened=f.call('open_recovery_target',**scope(dest),version=cold['version'],
                      offset=cold['rows'].index(selected),target=owner_target(selected),acknowledge_open=True)
        target=opened['input']
        f.check('Opening the interrupted record requires a decision and starts no inference',
                target['entry_id']==pending['entry_id'] and target['phase']=='uncertain' and len(f.packets())==2)
        f.call('retry_input',**scope(dest),**exact(target),allow_uncertain=False,success=False)
        one=f.call('enqueue_context',**scope(dest),**request)
        two=f.call('enqueue',**scope(dest),**waiting)
        prior=f.cli('inspect_project_copy',**f.ids,**copy)
        repeated=f.call('apply_project_copy',**f.ids,**copy)
        f.check('Both identities and the original receipt survive restart and withdrawal',
                one['duplicate_suppressed'] and two['duplicate_suppressed']
                and prior['reference']==adopted['reference'] and repeated['receipt']['duplicate']
                and f.call('context',**scope(dest))==adopted and len(f.packets())==2)
        f.report['walkthrough']=dict(fictional=True,from_chat='Program desk',to_chat='Guest guide',
            old=OLD,original=assembled,read_chunks=[len(excerpt['text']),len(second['text'])],
            text_sha256=hashlib.sha256(assembled.encode()).hexdigest(),
            excluded=page['excluded_count'],visible=len(page['items']),selected=1,source=lineage,
            before_messages=off['message_count'],selected_messages=on['message_count'],
            selected_context=adopted['reference'],original_revision=a['revision'],copy_revision=adopted['revision'],
            approved_sha256=on['runtime_payload_sha256'],queued_sha256=frozen['runtime_payload_sha256'],
            dispatch_sha256=result['context']['request_sha256'],question=QUESTION,
            message_roles=[m['role'] for m in messages],turn=turn,actual_body_recorded=evidence['request_body_recorded'],
            response_reference=evidence['response_reference'],interrupted_entry=target['entry_id'],
            before_restart=2,after_restart=len(f.packets()),uncertainty=target['phase'])
        f.shutdown()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--report',required=True,type=Path)
    run(parser.parse_args().report)
