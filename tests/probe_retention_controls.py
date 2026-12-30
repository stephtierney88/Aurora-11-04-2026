"""Verify six retention toggles and their boolean SET/query counterparts.

Historical pre-repair observations are retained in Implementation321 evidence. Selected real AST
bodies use synthetic history and an owned inbox/journal. No runtime import,
provider, native input/capture, process or GUI is started.
"""
import argparse
import ast
import copy
import datetime
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'tests'))
import test_aurora_history_controls as history_tests
import test_aurora_command_ingress as ingress
from aurora_command_contracts import describe_command_contract, command_failure_stops_batch, parse_boolean_command_arguments
from aurora_control_plane import MutationAdmissionJournal
from aurora_default_profiles import PROFILE_FIELDS
from aurora_retention_controls import parse_retention_arguments, retention_policy_snapshot
from aurora_history_controls import current_history_actor
from aurora_runtime_work import WorkCancelled

# command suffixes differ from the stored setting names; do not infer one from another.
ROWS=(
    ('TOGGLE_UMSGS','toggle_unimportant_messages_command','SET_UNIMPORTANT_MESSAGES','set_unimportant_messages_command','set_unimportant_messages_enabled','enable_unimportant_messages'),
    ('TOGGLE_IMSGS','toggle_important_messages_command','SET_IMPORTANT_MESSAGES','set_important_messages_command','set_important_messages_enabled','enable_important_messages'),
    ('TOGGLE_ADD_UMSGS_TO_HISTORY','toggle_add_umsgs_to_history_command','SET_ADD_UMSGS_TO_HISTORY','set_add_umsgs_to_history_command','set_add_umsgs_to_history_enabled','ADD_UMSGS_TO_HISTORY'),
    ('TOGGLE_ADD_IMSGS_TO_HISTORY','toggle_add_imsgs_to_history_command','SET_ADD_IMSGS_TO_HISTORY','set_add_imsgs_to_history_command','set_add_imsgs_to_history_enabled','ADD_IMSGS_TO_HISTORY'),
    ('TOGGLE_UMSGS_DECAY_CHECK','toggle_umsgs_decay_check_command','SET_UMSGS_DECAY_CHECK','set_umsgs_decay_check_command','set_umsgs_decay_check_enabled','CHECK_UMSGS_DECAY'),
    ('TOGGLE_IMSGS_DECAY_CHECK','toggle_imsgs_decay_check_command','SET_IMSGS_DECAY_CHECK','set_imsgs_decay_check_command','set_imsgs_decay_check_enabled','CHECK_IMSGS_DECAY'),
)
OWNED=[]


def run():
    fixture=history_tests.HistoryRuntimeTests(methodName='runTest');fixture.setUp()
    scope=fixture.scope;ing=fixture.fixture;directory=ing.temp.name
    resource=dict(path=directory,purpose='retention contract regression journal');OWNED.append(resource)
    checks=[];observations=[];display=[];feedback=[];suppressed=[]
    keys=[r[-1] for r in ROWS]

    def check(name,ok):
        checks.append(dict(name=name,passed=bool(ok)))
        assert ok,name

    def reset():
        scope.update({key:True for key in keys});fixture.store.clear();ing.executed.clear()
        display.clear();feedback.clear();suppressed.clear()
        scope['display_message']=lambda *a:display.append(list(a))
        scope['append_runtime_feedback']=feedback.append
        scope.update(MESSAGE_POLICY_MODE='legacy',UMSGS_DECAY=1000000,IMGS_DECAY=1000000)

    def values():return {key:scope[key] for key in keys}

    def dispatch(text,**kw):
        before=values();result=None;error=None
        try:result=scope['handle_commands'](text,**kw)
        except Exception as failure:error=dict(type=type(failure).__name__,message=str(failure))
        row=dict(command=text,before=before,after=values(),result=result,raised=error,display=copy.deepcopy(display))
        observations.append(row)
        return row

    def fail(*args):raise ValueError('synthetic feedback failure after policy assignment')

    try:
        names=[name for r in ROWS for name in (r[1],r[3],r[4])]+['_parse_boolean_command_arg','message_decay_settings','execute_retention_command']
        nodes=[copy.deepcopy(ingress.FUNCTIONS[n]) for n in names]
        for node in nodes:node.decorator_list=[]
        scope.update(parse_boolean_command_arguments=parse_boolean_command_arguments,
            parse_retention_arguments=parse_retention_arguments, retention_policy_snapshot=retention_policy_snapshot,
            current_history_actor=current_history_actor, WorkCancelled=WorkCancelled, SETTINGS_TRANSACTION_LOCK=threading.RLock())
        scope['transcript_runtime']=SimpleNamespace(observe_suppressed=lambda *a,**kw:suppressed.append(kw))
        exec(compile(ast.Module(body=nodes,type_ignores=[]),str(ROOT/'aurora2.py'),'exec'),scope)
        for toggle,handler,setter,shandler,_,_ in ROWS:
            scope['command_dispatch'][toggle]=scope[handler];scope['command_dispatch'][setter]=scope[shandler]

        for toggle,_,setter,_,mutator,key in ROWS:
            reset();r=dispatch(toggle+'()')
            check('toggle valid '+toggle,r['result']['success'] and scope[key] is False)
            check('toggle back '+toggle,dispatch(toggle+'()')['result']['success'] and scope[key] is True)
            check('lowercase remains valid '+toggle,dispatch(toggle.lower()+'()')['result']['success'] and scope[key] is False)
            check('reviewed toggle contract '+toggle,describe_command_contract(toggle)['parameter_validation']=='pre_dispatch' and command_failure_stops_batch(toggle))
            reset();r=dispatch('UPDATE_NOTES(prefix); '+toggle+'(unused); UPDATE_NOTES(tail)')
            check('malformed whole batch rejected '+toggle,not r['result']['success'] and scope[key] is True and not ing.executed)
            check('no mutation receipts for rejected batch '+toggle,not r['result']['setting_results'] and not r['result']['history_command_results'])
            reset()
            def fail_first_display(*args):
                display.append(list(args))
                if len(display)==1:fail()
            scope['display_message']=fail_first_display;r=dispatch(toggle+'(); UPDATE_NOTES(tail)')
            check('notification failure retains verified mutation '+toggle,scope[key] is False and r['result']['history_command_results'][0]['notification_error'])
            check('notification fault does not misclassify success '+toggle,r['result']['success'] and len(ing.executed)==1)
            reset();scope['display_message']=fail;r=dispatch(toggle+'(); UPDATE_NOTES(tail)')
            check('persistent notification fault keeps typed success '+toggle,not r['raised'] and r['result']['success'] and scope[key] is False and len(ing.executed)==1 and r['result']['history_command_results'][0]['notification_error'])
            reset();generation=scope['COMMAND_WORK'].current().generation;scope['COMMAND_WORK'].cancel('pre-dispatch fixture')
            r=dispatch(toggle+'()',command_generation=generation)
            check('stale generation blocks toggle '+toggle,r['before']==r['after'] and r['result']['cancelled_commands'])
            reset()
            def cancel_display(*a):scope['COMMAND_WORK'].cancel('post-effect fixture')
            scope['display_message']=cancel_display;r=dispatch(toggle+'(); UPDATE_NOTES(tail)')
            check('post-effect cancellation stops tail '+toggle,scope[key] is False and not ing.executed and r['result']['cancelled_commands'])

            for text,expected in [('on',True),('TRUE',True),('1',True),('yes',True),('off',False),('FALSE',False),('0',False),('no',False)]:
                reset();r=dispatch(setter+'('+text+')')
                check('setter alias '+setter+' '+text,r['result']['success'] and scope[key] is expected)
            reset();scope[key]=False;r=dispatch(setter+'()')
            check('setter query preserves state '+setter,r['result']['success'] and r['after']==r['before'] and bool(display))
            reset();r=dispatch('UPDATE_NOTES(prefix); '+setter+'(off,unused)')
            check('reviewed setter rejects complete malformed batch '+setter,not r['result']['success'] and not ing.executed and r['before']==r['after'])
            reset();scope['append_runtime_feedback']=fail;r=dispatch(setter+'(off); UPDATE_NOTES(tail)')
            check('setter fault stops tail but keeps assignment '+setter,scope[key] is False and not ing.executed and not r['result']['success'])
            check('setter fault keeps observed policy '+setter,r['result']['history_command_results'][0]['effect_status']=='failed_uncertain' and r['result']['history_command_results'][0]['after']['values'][key] is False)
            check('profile shares existing setter '+setter,PROFILE_FIELDS['advanced.'+key.lower()]==(mutator,'boolean',''))

            reset();ing.authorize();identity='322-'+toggle
            ing.send(toggle+'()',request_id=identity);ing.poll();first=scope[key]
            ing.send(toggle+'()',request_id=identity);ing.poll()
            check('exact duplicate suppressed '+toggle,first is False and scope[key] is first)
            ing.journal=MutationAdmissionJournal(directory,session_id='322-reopen-'+toggle)
            ing.send(toggle+'()',request_id=identity);ing.poll()
            check('reopened duplicate not replayed '+toggle,scope[key] is first)
            ing.send(setter+'(on)',request_id=identity);ing.poll()
            check('conflicting duplicate not applied '+toggle,scope[key] is first)

        # Real history append body, synthetic storage/clock/position and transcript observer.
        for _,_,setter,_,_,key in ROWS[:4]:
            for exemption in ('None','Pinned','Init','Special','Handoff','Image'):
                reset();old=history_tests.row('old');fixture.store.append(old)
                dispatch(setter+'(off)')
                expected_block=(exemption in {'Pinned','Init','Special','Handoff'}) == (key in {'enable_important_messages','ADD_IMSGS_TO_HISTORY'})
                scope['update_chat_history']('user','new',exemption=exemption)
                check('class admission '+key+' '+exemption,(len(fixture.store)==1)==expected_block and old in fixture.store)
                check('suppression evidence '+key+' '+exemption,bool(suppressed)==expected_block)

        class Clock(datetime.datetime):
            @classmethod
            def now(cls,tz=None):return cls(2026,11,13,12,0,0)
        scope['datetime']=SimpleNamespace(datetime=Clock)
        for ordinary,important in ((False,False),(False,True),(True,False),(True,True)):
            reset();scope.update(UMSGS_DECAY=10,IMGS_DECAY=10)
            old=[history_tests.row('ordinary',timestamp='2026-11-13 11:00:00'),history_tests.row('pin','Pinned','2026-11-13 11:00:00'),history_tests.row('image','Image','2026-11-13 11:00:00')]
            old[-1]['content']['type']='image';fixture.store[:]=copy.deepcopy(old)
            dispatch('SET_UMSGS_DECAY_CHECK('+str(ordinary).lower()+'); SET_IMSGS_DECAY_CHECK('+str(important).lower()+')')
            check('decay policy not immediate '+str((ordinary,important)),fixture.store==old)
            scope['update_chat_history']('user','append')
            text=[scope['history_text'](r) for r in fixture.store]
            check('append applies class decay '+str((ordinary,important)),('ordinary' not in text)==ordinary and ('pin' not in text)==important and 'image' in text)

        for enabled in (False,True):
            reset();scope.update(MESSAGE_POLICY_MODE='explicit',UMSGS_DECAY=10,IMGS_DECAY=10)
            inherited=history_tests.row('inherit',timestamp='2026-11-13 11:00:00')
            forced=history_tests.row('explicit expiry',timestamp='2026-11-13 11:00:00');forced['context_policy']={'decay_minutes':5}
            immune=history_tests.row('immune',timestamp='2026-11-13 11:00:00');immune['context_policy']={'decay_minutes':-1}
            fixture.store[:]=[inherited,forced,immune]
            dispatch('SET_UMSGS_DECAY_CHECK('+str(enabled).lower()+'); SET_IMSGS_DECAY_CHECK('+str(enabled).lower()+')')
            scope['update_chat_history']('user','append')
            text=[scope['history_text'](r) for r in fixture.store]
            check('explicit threshold and immunity independent of inherited switch '+str(enabled),'explicit expiry' not in text and 'immune' in text)
            check('explicit inherited threshold follows global switch '+str(enabled),('inherit' not in text)==enabled)
        reset();scope['UMSGS_DECAY']=10;fixture.store.append(history_tests.row('expired ordinary',timestamp='2026-11-13 11:00:00'))
        dispatch('SET_UNIMPORTANT_MESSAGES(off)');scope['update_chat_history']('user','blocked')
        check('suppressed append does not run expiry',len(fixture.store)==1)
        scope['update_chat_history']('user','accepted important',exemption='Pinned')
        check('accepted important append can expire old ordinary rows',not any(scope['history_text'](r)=='expired ordinary' for r in fixture.store))

        return dict(audit_completed=True,production_correctness_pass=True,check_count=len(checks),checks=checks,
            observations=observations,selected=[dict(toggle=r[0],setter=r[2],state=r[-1],profile='advanced.'+r[-1].lower()) for r in ROWS],
            findings=[],owned_root=directory,scope='Guarded AST contracts/history; not imported/main or live qualification')
    finally:
        fixture.doCleanups();resource['absent_after_cleanup']=not Path(directory).exists()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--report',required=True,type=Path);args=parser.parse_args()
    if args.report.exists():parser.error('report must not already exist')
    try:report=run()
    except Exception as error:
        args.report.write_text(json.dumps(dict(audit_completed=False,error=repr(error),owned_resources=OWNED),indent=2),encoding='utf-8');raise
    report['owned_root_absent']=not Path(report['owned_root']).exists()
    args.report.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(dict(audit_completed=True,checks=report['check_count'],findings=len(report['findings']),owned_root_absent=report['owned_root_absent'])))
