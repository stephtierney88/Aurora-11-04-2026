"""Imported retention contracts, persisted receipts and synthetic history consumers.

Reuse the owned hidden-child launcher; no main loop, provider or native input.
"""
import argparse
import json
from pathlib import Path

from offline_image_history import run_smoke
from offline_runtime_smoke import CONTRACT_IMPORT_GUARD, CONTRACT_FIXTURE


FIXTURE = CONTRACT_IMPORT_GUARD + CONTRACT_FIXTURE.rsplit('runtime.main()', 1)[0] + r'''
import copy
import datetime
import json
import queue
import threading
from unittest.mock import patch
from aurora_control_plane import append_bridge_request, journal_offsets, wait_for_command_receipt, MutationAdmissionJournal
from aurora_retention_controls import RETENTION_FIELDS, RETENTION_TOGGLES, RETENTION_SETS, BOOLEAN_VALUES

runtime.display_message=lambda *a,**k:None
runtime.write_control_panel_state_snapshot=lambda *a,**k:None
runtime.maybe_run_game_focus_recovery=lambda *a,**k:None
runtime.pyautogui.position=lambda:SimpleNamespace(x=0,y=0)
runtime.active_command_queue=queue.Queue()
results,errors,recent=queue.Queue(),queue.Queue(),[]
context=SimpleNamespace(command_result_queue=results,shared_recent_executed_actions=recent,
    drawing_output_queue=queue.Queue(),shared_image_history=[],image_history_queue=queue.Queue())
runtime.active_runtime_context=context
checks=[];receipts=[];counter=0;proof={};worker=None
mutators=(runtime.set_unimportant_messages_enabled,runtime.set_important_messages_enabled,
    runtime.set_add_umsgs_to_history_enabled,runtime.set_add_imsgs_to_history_enabled,
    runtime.set_umsgs_decay_check_enabled,runtime.set_imsgs_decay_check_enabled)

def check(name,condition):
    checks.append(dict(name=name,passed=bool(condition)))
    assert condition,name

def drain():
    deadline=time.monotonic()+5
    while runtime.active_command_queue.unfinished_tasks and time.monotonic()<deadline:time.sleep(.005)
    assert not runtime.active_command_queue.unfinished_tasks,'command worker timed out'
    runtime.drain_runtime_command_results(context)
    assert errors.empty(),'command worker reported an error'

def bridge(text, expected='processed', request_id=None):
    global counter
    counter+=1; offsets=journal_offsets(Path.cwd())
    request=append_bridge_request(Path.cwd(),text,raw=True,client_id='retention323',request_id=request_id or f'retention-{counter}')
    runtime.poll_external_inbox_messages();drain()
    receipt=wait_for_command_receipt(Path.cwd(),request['request_id'],client_id=request['client_id'],offsets=offsets,timeout_seconds=2)
    check('terminal receipt '+request['request_id'],receipt.get('terminal') is True)
    if expected is not None:check('receipt status '+request['request_id'],receipt.get('status')==expected)
    receipts.append(copy.deepcopy(receipt))
    return receipt

def values():return {key:getattr(runtime,key) for key in RETENTION_FIELDS}

def reset_policy():
    # Synthetic setup uses the same existing setters, not a second policy store.
    for setter in mutators:setter(True)
    runtime.set_umsgs_decay_check_enabled(False);runtime.set_imsgs_decay_check_enabled(False)
    runtime.MESSAGE_POLICY_MODE='legacy';runtime.UMSGS_DECAY=10;runtime.IMGS_DECAY=10

def old_row(text,exemption='None',policy=None):
    row=dict(role='user',timestamp=(datetime.datetime.now()-datetime.timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S'),
        Exemption=exemption,content={'type':'text','text':text})
    if policy is not None:row['context_policy']=policy
    return row

def seed(rows):
    with runtime.HISTORY_LOCK:
        runtime.publish_chat_history(copy.deepcopy(rows),'fixture_retention_seed',actor='fixture')
        runtime.ensure_message_ids(runtime.get_chat_history_store())

def texts():return [runtime.history_text(row) for row in runtime.get_chat_history_store()]

def events_since(sequence):
    recorder=runtime.TRANSCRIPT_RECORDER
    return recorder.store.read(recorder.conversation_id,after=sequence,limit=1000)['events']

try:
    check('actual startup offline with live lock',not runtime.SEND_TO_MODEL and not runtime.ENABLE_MODEL_RESPONSES and runtime.RUNTIME_SETTING_LOCKS['live'])
    runtime.set_agent_running(True)
    worker=threading.Thread(target=runtime.command_handler,args=(runtime.active_command_queue,results,recent,errors),name='aurora-retention323')
    worker.start()
    for name,field in RETENTION_SETS.items():
        for text,value in BOOLEAN_VALUES.items():
            before=values();receipt=bridge(name.lower()+'(" '+text.upper()+' ")')
            result=receipt['history_command_results'][0]
            check('typed observed policy '+name+' '+text,result['before']['values']==before and result['after']['values']==values() and values()[field] is value)
            check('policy evidence scope '+name+' '+text,result['result_kind']=='retention_policy' and result['version_scope']=='retention_policy' and result['operation']=='set')
        before=values();result=bridge(name+'()')['history_command_results'][0]
        check('no-arg query preserves policy '+name,result['operation']=='query' and not result['changed'] and before==values() and result['before_version']==result['after_version'])
    for name,field in RETENTION_TOGGLES.items():
        for _ in range(2):
            before=values();result=bridge(name.lower()+'()')['history_command_results'][0]
            check('toggle uses observed current flag '+name,result['operation']=='toggle' and result['changed'] and values()[field] is not before[field])
    for name in RETENTION_TOGGLES:
        before=values();receipt=bridge('TOGGLE_UMSGS(); '+name+'(unused)',expected=None)
        check('malformed toggle blocks whole batch '+name,receipt['status']!='processed' and not receipt.get('executed_commands') and before==values())
    for name in RETENTION_SETS:
        before=values();receipt=bridge('TOGGLE_UMSGS(); '+name+'(off,extra)',expected=None)
        check('surplus SET blocks whole batch '+name,receipt['status']!='processed' and before==values())

    # Save all existing fields, then explicitly apply only the six selected flags.
    for setter,value in zip(mutators,(True,False,True,False,True,False)):setter(value)
    saved={key.lower():value for key,value in values().items()}
    bridge('SAVE_PERSONAL_DEFAULTS()')
    document=json.loads(Path(runtime.personal_defaults_path).read_text())
    check('all six saved fields use existing names',all(document['advanced'][key] is value for key,value in saved.items()))
    Path(runtime.personal_defaults_path).write_text(json.dumps({'advanced':saved,'fixture_extension':{'retained':True}}),encoding='utf-8')
    for setter,value in zip(mutators,saved.values()):setter(not value)
    applied=bridge('APPLY_PERSONAL_DEFAULTS(changed_only)')['default_profile_results'][0]
    check('partial profile uses shared setters',applied['success'] and {key.lower():value for key,value in values().items()}==saved and set(applied['changed_fields'])=={'advanced.'+key for key in saved})
    reapplied=bridge('APPLY_PERSONAL_DEFAULTS()')['default_profile_results'][0]
    check('legacy profile reapply preserved',reapplied['success'] and {key.lower():value for key,value in values().items()}==saved)
    bridge('SAVE_PERSONAL_DEFAULTS()')
    check('unknown profile fields survive',json.loads(Path(runtime.personal_defaults_path).read_text())['fixture_extension']=={'retained':True})
    for name,field in RETENTION_SETS.items():
        check('post-profile query '+field,bridge(name+'()')['history_command_results'][0]['requested_value'] is saved[field.lower()])

    original_feedback=runtime.append_runtime_feedback
    original_display=runtime.display_message
    def fail_feedback(text):
        if text.startswith(('Unimportant messages','Important messages','Add unimportant messages','Add important messages','Unimportant-message decay','Important-message decay')):
            raise OSError('owned retention feedback fault323')
        return original_feedback(text)
    def fail_display(role,text,*a,**kw):
        if '"result_kind": "retention_policy"' in str(text):
            raise ValueError('owned retention display fault323')
        return original_display(role,text,*a,**kw)
    for index,(name,field) in enumerate(RETENTION_TOGGLES.items()):
        before=values();tail='TOGGLE_IMSGS()' if field!='enable_important_messages' else 'TOGGLE_UMSGS()'
        with patch.object(runtime,'append_runtime_feedback',fail_feedback),patch.object(runtime,'display_message',fail_display):
            receipt=bridge(name+'(); '+tail,expected='failed',request_id='fault323-'+str(index))
        result=receipt['history_command_results'][0]
        check('uncertainty persists through display fault '+name,result['effect_status']=='failed_uncertain' and result['changed'] and result.get('notification_error') and values()[field] is not before[field])
        check('fault blocks tail '+name,receipt['blocked_commands']==[tail] and all(values()[k]==v for k,v in before.items() if k!=field))
        duplicate=bridge(name+'(); '+tail,expected=None,request_id='fault323-'+str(index))
        check('failed duplicate preserves original evidence '+name,duplicate.get('duplicate_suppressed') and duplicate['history_command_results']==receipt['history_command_results'] and values()==result['after']['values'])
    with patch.object(runtime,'display_message',fail_display):
        notice=bridge('TOGGLE_UMSGS()')['history_command_results'][0]
    check('display-only fault retains verified outcome',notice['success'] and notice['notification_error'] and notice['effect_status']=='applied')

    original_feedback=runtime.append_runtime_feedback
    def cancel_feedback(text):
        original_feedback(text)
        if text.startswith('Unimportant messages'):runtime.COMMAND_WORK.cancel('owned retention post-assignment cancellation323')
    before=values()
    with patch.object(runtime,'append_runtime_feedback',cancel_feedback):
        receipt=bridge('TOGGLE_UMSGS(); TOGGLE_IMSGS()',expected='cancelled')
    result=receipt['history_command_results'][0]
    check('cancellation keeps observed effect and stops tail',result['cancelled'] and result['effect_status']=='failed_uncertain' and values()['enable_unimportant_messages'] is not before['enable_unimportant_messages'] and values()['enable_important_messages']==before['enable_important_messages'])
    first=bridge('TOGGLE_UMSGS()',request_id='toggle323');effect=values()
    duplicate=bridge('TOGGLE_UMSGS()',expected=None,request_id='toggle323')
    check('successful duplicate preserves original outcome',duplicate.get('duplicate_suppressed') and duplicate.get('admission_status')=='duplicate_terminal' and duplicate['history_command_results']==first['history_command_results'] and values()==effect)
    conflict=bridge('TOGGLE_IMSGS()',expected=None,request_id='toggle323')
    check('conflicting request cannot alter policy',conflict['status']!='processed' and values()==effect)
    reopened=MutationAdmissionJournal(Path.cwd(),session_id='retention323-reopened')
    check('reopened journal retains duplicate proof',reopened.reserve('TOGGLE_UMSGS()',client_id='retention323',request_id='toggle323')['decision']=='duplicate_terminal')

    consumer_proof=[]
    for mode in ('legacy','metadata','full_text'):
        reset_policy();seed([]);bridge('SET_TRANSCRIPT_RECORDING('+mode+')')
        for name,field in list(RETENTION_SETS.items())[:4]:
            reset_policy();bridge(name+'(off)')
            for exemption in ('None','Pinned','Init','Special','Handoff','Image'):
                old=old_row('retained-before-gate');seed([old]);before=copy.deepcopy(runtime.get_chat_history_store())
                sequence=runtime.TRANSCRIPT_RECORDER.last_seq if mode!='legacy' else None
                runtime.update_chat_history('user','retention323-new',exemption=exemption)
                blocked=(exemption in {'Pinned','Init','Special','Handoff'})==(field in {'enable_important_messages','ADD_IMSGS_TO_HISTORY'})
                check(mode+' class admission '+field+' '+exemption,(runtime.get_chat_history_store()==before)==blocked and 'retained-before-gate' in texts())
                if mode!='legacy':
                    suppressed=[row for row in events_since(sequence) if row['kind']=='append_suppressed']
                    check(mode+' suppression record '+field+' '+exemption,bool(suppressed)==blocked)
                    if suppressed:
                        entry=suppressed[-1]['payload']['entry']
                        check(mode+' body coverage '+field+' '+exemption,entry.get('content')=='retention323-new' if mode=='full_text' else entry.get('body_stored') is False and 'content' not in entry)
        for ordinary,important in ((False,False),(False,True),(True,False),(True,True)):
            reset_policy();seed([old_row('ordinary'),old_row('pin','Pinned'),old_row('image','Image')])
            before=copy.deepcopy(runtime.get_chat_history_store())
            bridge('SET_UMSGS_DECAY_CHECK('+str(ordinary)+'); SET_IMSGS_DECAY_CHECK('+str(important)+')')
            check(mode+' no immediate sweep '+str((ordinary,important)),[row for row in runtime.get_chat_history_store() if row.get('Exemption')!='PinnedInfo']==before)
            runtime.update_chat_history('user','admitted')
            text=texts()
            check(mode+' inherited decay '+str((ordinary,important)),('ordinary' not in text)==ordinary and ('pin' not in text)==important and 'image' in text)
        for enabled in (False,True):
            reset_policy();runtime.MESSAGE_POLICY_MODE='explicit'
            seed([old_row('inherit'),old_row('explicit',policy={'decay_minutes':5}),old_row('immune',policy={'decay_minutes':-1})])
            bridge('SET_UMSGS_DECAY_CHECK('+str(enabled)+')')
            runtime.update_chat_history('user','admitted explicit')
            text=texts()
            check(mode+' explicit expiry and immunity '+str(enabled),('inherit' not in text)==enabled and 'explicit' not in text and 'immune' in text)
        reset_policy();seed([old_row('expire-after-admission')])
        bridge('SET_UMSGS_DECAY_CHECK(on); SET_ADD_UMSGS_TO_HISTORY(off)')
        runtime.update_chat_history('user','suppressed')
        check(mode+' suppressed append does not trigger expiry','expire-after-admission' in texts())
        runtime.update_chat_history('user','admitted important',exemption='Pinned')
        check(mode+' admitted important expires ordinary','expire-after-admission' not in texts())
        if mode!='legacy':
            recorder=runtime.TRANSCRIPT_RECORDER
            verification=recorder.store.verify(recorder.conversation_id)
            consumer_proof.append(dict(mode=mode,recording=recorder.snapshot(),verification=verification))
            check(mode+' recording remains healthy',not recorder.error and recorder.gaps==0 and verification['unresolved_intents']==0)
    proof['consumers']=consumer_proof
    state=runtime.build_control_panel_state_snapshot()
    check('panel exports saved retention profile',all(state['defaults']['personal_profile']['advanced'][key] is value for key,value in saved.items()))
    check('native and network guards unused',not Path('forbidden-native-input.txt').exists())
    check('live stays disabled',not runtime.SEND_TO_MODEL and not runtime.ENABLE_MODEL_RESPONSES and runtime.RUNTIME_SETTING_LOCKS['live'])
    proof['status']='passed'
except BaseException as error:
    proof.update(status='failed',error=repr(error))
    raise
finally:
    runtime.set_agent_running(False)
    if worker is not None:worker.join(3)
    proof.update(checks=checks,check_count=len(checks),receipts=receipts,owned_threads_stopped=worker is None or not worker.is_alive(),
        real_api_calls=0,native_input_capture_calls=0,synthetic_import_captures=len(import_capture_calls),main_loop=False)
    Path('proof.json').write_text(json.dumps(proof,indent=2),encoding='utf-8')
    assert worker is None or not worker.is_alive(),'owned command worker still running'
'''


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--report',type=Path,required=True)
    args=parser.parse_args()
    result=run_smoke(args.report,fixture=FIXTURE,prefix='.aurora-retention323-')
    print(json.dumps(dict(status=result['status'],checks=result['proof']['check_count'],
        receipts=len(result['proof']['receipts']),ownership=result['ownership'],fixture_removed=result['fixture_removed'])))
