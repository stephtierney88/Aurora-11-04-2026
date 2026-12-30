"""Bounded CF2d qualification of image retention/detail command behavior.

Executes selected real AST bodies with the existing isolated ingress harness.
No runtime import, provider, capture, native input or GUI. The original317 defect
observations are preserved in its report;318 checks the repaired scoped contract.
"""
import argparse
import ast
import copy
import datetime
import json
from pathlib import Path
import sys
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
import test_aurora_command_ingress as ingress
import aurora_message_policy as message_policy
from aurora_command_contracts import describe_command_contract, command_failure_stops_batch
from aurora_control_plane import MutationAdmissionJournal
from aurora_history_controls import HISTORY_RESULT_SCHEMA
from aurora_image_history_controls import parse_image_history_arguments, image_history_policy_snapshot

COMMANDS = {
    'SET_MAX_IMAGES_IN_HISTORY': 'set_max_images_in_history_command',
    'SET_HIGH_DETAIL': 'set_high_detail_command',
    'SET_LATEST_IMAGE_DETAIL': 'set_latest_image_detail_command',
    'TOGGLE_LATEST_IMAGE_DETAIL': 'toggle_latest_image_detail_command',
}
STATE = ('MAX_IMAGES_IN_HISTORY', 'High_Detail', 'latest_image_detail')
OWNED_RESOURCES = []


def run():
    fixture = ingress.RuntimeIngressTests()
    fixture.setUp()
    owned_root = fixture.temp.name
    resource = dict(root=owned_root, purpose='synthetic ingress journal audit')
    OWNED_RESOURCES.append(resource)
    checks, observations, console, feedback, history, publications = [], [], [], [], [], []
    scope = fixture.scope

    def check(name, condition):
        checks.append(dict(name=name, passed=bool(condition)))
        if not condition:
            raise AssertionError(name)

    def reset():
        scope.update(MAX_IMAGES_IN_HISTORY=3, High_Detail=0, latest_image_detail='low')
        console.clear(); feedback.clear(); fixture.executed.clear()
        scope['append_runtime_feedback'] = feedback.append

    def dispatch(text, **kwargs):
        before = {key: scope[key] for key in STATE}
        result = scope['handle_commands'](text, **kwargs)
        row = dict(command=text, before=before, after={key: scope[key] for key in STATE},
                   success=result['success'], executed=result['executed_commands'],
                   failed=result['failed_commands'], blocked=result['blocked_commands'],
                   cancelled=result['cancelled_commands'], console=copy.deepcopy(console),
                   typed_results=len(result['setting_results']) + len(result['history_command_results']),
                   policy_results=copy.deepcopy(result['history_command_results']))
        observations.append(row)
        return row

    try:
        names = list(COMMANDS.values()) + ['set_max_images_in_history', 'set_high_detail',
            'set_latest_image_detail', 'normalize_image_detail', 'manage_image_history', 'execute_image_history_command']
        nodes = [copy.deepcopy(ingress.FUNCTIONS[name]) for name in names]
        for node in nodes:
            node.decorator_list = []
        scope.update(ALLOWED_IMAGE_DETAIL_LEVELS={'low', 'high', 'auto', 'original'},
            IMAGE_DETAIL_CHOICES_TEXT='low|high|auto|original',
            display_message=lambda *args: console.append(list(args)),
            HISTORY_LOCK=threading.RLock(), SETTINGS_TRANSACTION_LOCK=threading.RLock(),
            HISTORY_RESULT_SCHEMA=HISTORY_RESULT_SCHEMA, parse_image_history_arguments=parse_image_history_arguments,
            image_history_policy_snapshot=image_history_policy_snapshot,
            TRANSCRIPT_MODE='legacy', MESSAGE_POLICY_MODE='legacy',
            Recent_images_High=0, message_policy=message_policy,
            get_chat_history_store=lambda: history,
            publish_chat_history=lambda rows, reason, **kw: publications.append(copy.deepcopy(rows)))
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(ROOT/'aurora2.py'), 'exec'), scope)
        scope['command_dispatch'].update({name: scope[handler] for name, handler in COMMANDS.items()})

        valid = [
            ('SET_MAX_IMAGES_IN_HISTORY(0)', 'MAX_IMAGES_IN_HISTORY', 0),
            ('SET_MAX_IMAGES_IN_HISTORY(12)', 'MAX_IMAGES_IN_HISTORY', 12),
            ('SET_HIGH_DETAIL(-2)', 'High_Detail', -2),
            ('SET_HIGH_DETAIL(0)', 'High_Detail', 0),
            ('SET_HIGH_DETAIL(2)', 'High_Detail', 2),
            *[(f'SET_HIGH_DETAIL({v})', 'High_Detail', v) for v in ('true', 'all', 't', 'a')],
            *[(f'SET_LATEST_IMAGE_DETAIL({v})', 'latest_image_detail', v) for v in ('low', 'high', 'auto', 'original')],
            ('set_latest_image_detail(" HIGH ")', 'latest_image_detail', 'high'),
        ]
        for text, key, value in valid:
            reset(); row=dispatch(text)
            check('valid form '+text, row['success'] and row['after'][key]==value)
            check('typed policy receipt '+text, row['typed_results']==1 and
                  row['policy_results'][0]['after']['values'][key.lower() if key!='High_Detail' else 'high_detail']==value)

        invalid = ['SET_MAX_IMAGES_IN_HISTORY()', 'SET_MAX_IMAGES_IN_HISTORY(-1)',
                   'SET_MAX_IMAGES_IN_HISTORY(1.5)', 'SET_HIGH_DETAIL()',
                   'SET_HIGH_DETAIL(nope)', 'SET_LATEST_IMAGE_DETAIL()',
                   'SET_LATEST_IMAGE_DETAIL(nope)']
        for text in invalid:
            reset(); row=dispatch(text+'; SHOW_RUNTIME()')
            check('invalid reported failed '+text, not row['success'] and bool(row['failed']))
            check('invalid leaves values unchanged '+text, row['before']==row['after'])
            check('invalid rejects batch before dispatch '+text, not row['executed'])

        for text in ['SET_MAX_IMAGES_IN_HISTORY(1,unused)', 'SET_HIGH_DETAIL(-1,unused)',
                     'SET_LATEST_IMAGE_DETAIL(high,unused)', 'TOGGLE_LATEST_IMAGE_DETAIL(unused)']:
            reset(); row=dispatch(text)
            check('surplus rejects without mutation '+text, not row['success'] and row['after']==row['before'])

        reset(); row=dispatch('SET_MAX_IMAGES_IN_HISTORY(1); SET_HIGH_DETAIL(nope)')
        check('invalid tail rejects earlier mutation', not row['success'] and row['after']['MAX_IMAGES_IN_HISTORY']==3 and not row['executed'])

        for initial, expected in [('low','high'),('high','low'),('auto','low'),('original','low')]:
            reset(); scope['latest_image_detail']=initial
            row=dispatch('TOGGLE_LATEST_IMAGE_DETAIL()')
            check('toggle compatibility from '+initial, row['after']['latest_image_detail']==expected)

        for error_type in (ValueError, OSError):
            reset()
            def fail_feedback(text, error_type=error_type):
                raise error_type('synthetic feedback failure after mutation')
            scope['append_runtime_feedback']=fail_feedback
            row=dispatch('SET_MAX_IMAGES_IN_HISTORY(1); SHOW_RUNTIME()')
            check('feedback failure commits value '+error_type.__name__, row['after']['MAX_IMAGES_IN_HISTORY']==1)
            check('feedback failure tail blocked '+error_type.__name__, row['blocked']==['SHOW_RUNTIME()'])
            check('feedback uncertainty '+error_type.__name__, not row['success'] and
                  row['policy_results'][0]['effect_status']=='failed_uncertain' and row['policy_results'][0]['changed'])

        reset()
        generation=scope['COMMAND_WORK'].token().generation
        scope['COMMAND_WORK'].cancel('synthetic pre-dispatch cancellation')
        row=dispatch('TOGGLE_LATEST_IMAGE_DETAIL()', command_generation=generation)
        check('pre-dispatch cancellation does not toggle', row['after']==row['before'] and bool(row['cancelled']))
        reset(); fixture.authorize()
        fixture.send('TOGGLE_LATEST_IMAGE_DETAIL()',request_id='317-toggle')
        fixture.poll()
        first=scope['latest_image_detail']
        fixture.send('TOGGLE_LATEST_IMAGE_DETAIL()',request_id='317-toggle')
        fixture.poll()
        check('exact duplicate suppressed', first=='high' and scope['latest_image_detail']==first and
              any(r['event']=='mutation_duplicate_suppressed' for r in fixture.events))
        fixture.journal=MutationAdmissionJournal(owned_root,session_id='317-restarted-journal')
        fixture.send('TOGGLE_LATEST_IMAGE_DETAIL()',request_id='317-toggle')
        fixture.poll()
        check('journal reopen retains duplicate protection', scope['latest_image_detail']==first)
        fixture.send('SET_LATEST_IMAGE_DETAIL(low)',request_id='317-toggle')
        fixture.poll()
        check('same id changed payload does not execute', scope['latest_image_detail']==first)

        def images():
            return [dict(content=dict(type='image',data=f'synthetic-{n}',detail='low'),
                         timestamp=f'2026-11-13 00:00:0{n}') for n in range(3)]
        for value, expected in [(2,['low','high','high']),(-2,['high','high','low']),
                                 ('all',['high','high','high']), (0,['low','low','low']),
                                 (10**100,['high','high','high']),(-10**100,['high','high','high'])]:
            reset(); history[:]=images(); scope['High_Detail']=value
            scope['manage_image_history']('synthetic-2')
            check('detail consumer '+str(value), [r['content']['detail'] for r in history]==expected)
        reset(); history[:]=images()
        dispatch('SET_MAX_IMAGES_IN_HISTORY(0)')
        check('setting cap does not evict immediately',len(history)==3)
        scope['manage_image_history']('synthetic-2')
        check('zero cap evicts on consumer run',not history)
        reset(); history[:]=images(); history[0]['content']['sticky']=True
        scope['MAX_IMAGES_IN_HISTORY']=2
        scope['manage_image_history']('synthetic-2')
        check('sticky is not eviction immunity', len(history)==2 and history[0]['content']['data']=='synthetic-1')
        reset(); history[:]=images(); scope['MESSAGE_POLICY_MODE']='explicit'
        for row in history: row['context_policy']={'protect_eviction':True}
        scope['MAX_IMAGES_IN_HISTORY']=0
        scope['manage_image_history']('synthetic-2')
        check('explicit eviction protection can exceed cap',len(history)==3 and bool(scope['runtime_state'].get('image_retention_policy_note')))

        return dict(audit_completed=True, scoped_contract_checks_passed=True, production_correctness_pass=False, checks=checks,
            observations=observations, contracts={name:describe_command_contract(name) for name in COMMANDS},
            failure_stops_tail={name:command_failure_stops_batch(name) for name in COMMANDS},
            bridge_events=fixture.events, owned_root=owned_root,
            findings=[], repaired_findings=['Malformed/missing arguments reject the full batch before effects.',
                      'Surplus arguments reject, including for the toggle.',
                      'Post-mutation feedback failure preserves observed values/uncertainty and blocks the tail.',
                      'All four commands use reviewed validation and typed policy-only before/after receipts.'],
            scope='Selected real AST bodies, real parser/dispatcher/journal, synthetic state/history; not imported runtime/main loop or live acceptance',
            provider_calls=0,native_input_capture_calls=0,child_processes_started=0)
    finally:
        fixture.doCleanups()
        resource['absent_after_cleanup'] = not Path(owned_root).exists()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--report',required=True,type=Path)
    args=parser.parse_args()
    if args.report.exists(): parser.error('report must not already exist')
    try:
        report=run()
    except Exception as error:
        args.report.write_text(json.dumps(dict(audit_completed=False, error=repr(error),
            owned_resources=OWNED_RESOURCES),indent=2)+'\n',encoding='utf-8')
        raise
    report['owned_root_absent']=not Path(report['owned_root']).exists()
    args.report.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(dict(audit_completed=True,checks=len(report['checks']),
                         findings=len(report['findings']),owned_root_absent=report['owned_root_absent'])))
