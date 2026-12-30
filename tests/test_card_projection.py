"""Exact optional input projection; no provider/native I/O."""
import ast
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import aurora_card_projection as projection
from aurora_context_accounting import inspect_payload, source_manifest
from aurora_message_card_reads import inspect_or_read, parse_arguments
from aurora_runtime_work import WorkCancelled
from aurora_settings_registry import coerce_setting_value


def message(identity='one'):
    return dict(message_id=identity,role='assistant',content=dict(type='text',text='Original detailed evidence. '*900),
                description='Brief result',summary='Detailed result and remaining issue.',preferred_view='original')


def selection(rows, view='summary'):
    return json.dumps(dict(mode='selected',items=[dict(message_id=r['message_id'],
        revision=inspect_or_read(rows,[r['message_id']])['revision'],view=view) for r in rows]))


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.rows=[message()]
        self.messages=[dict(role='system',content='Keep this exact constraint.'),dict(role='assistant',content=self.rows[0]['content']['text'])]
        self.labels={0:dict(component='base_system'),1:dict(component='history',message_id='one')}

    def run_projection(self,config=None,**kwargs):
        return projection.project_request(self.messages,self.labels,self.rows,config or selection(self.rows),**kwargs)

    def test_off_is_identity_and_does_not_access_sources(self):
        out,labels,audit=projection.project_request(self.messages,self.labels,None,projection.LEGACY_CONFIG,full_context=False,
            frozen_completion=lambda _:self.fail('Off must not read saved evidence'))
        self.assertIs(out,self.messages);self.assertIs(labels,self.labels);self.assertEqual(audit['mode'],'off')

    def test_frozen_evidence_requires_explicit_valid_setting(self):
        options=json.loads(selection(self.rows))
        self.assertNotIn('completion_evidence',json.loads(projection.normalize_projection(json.dumps(options))))
        for value in ('current_task','current_or_frozen'):
            options['completion_evidence']=value
            canonical=projection.normalize_projection(json.dumps(options))
            self.assertEqual(coerce_setting_value('context.card_projection',canonical),canonical)
        for value in ('automatic',True,None,{},[]):
            options['completion_evidence']=value
            with self.subTest(value=value),self.assertRaises(ValueError):
                projection.normalize_projection(json.dumps(options))

    def test_selection_preserves_sources_and_estimates_actual_request(self):
        before=deepcopy((self.messages,self.labels,self.rows))
        out,labels,audit=self.run_projection()
        self.assertEqual((self.messages,self.labels,self.rows),before)
        self.assertEqual(out[0],self.messages[0]);self.assertIn(self.rows[0]['summary'],out[1]['content'])
        self.assertNotIn(self.rows[0]['description'],out[1]['content'])
        sources=source_manifest(out,labels)
        counted=inspect_payload(dict(model='fixture',messages=out),sources)
        old=inspect_payload(dict(model='fixture',messages=self.messages))
        self.assertLess(counted['text_estimate'],old['text_estimate'])
        self.assertEqual(counted['rows'][1]['card_source_revision'],audit['rows'][0]['revision'])
        self.assertEqual(counted['rows'][1]['card_completion_source'],'untracked_message')
        self.assertNotIn(self.rows[0]['summary'],json.dumps(audit))
        self.assertIn('originals preserved',projection.format_projection(audit))

    def test_description_links_summary_and_all_pointers_parse(self):
        out,_,_=self.run_projection(selection(self.rows,'description'))
        commands=[line for line in out[1]['content'].splitlines() if line.startswith('READ_MESSAGE_CARD(')]
        self.assertEqual(len(commands),4)
        for command in commands:parse_arguments(command[len('READ_MESSAGE_CARD('):-1].split(','))

    def test_display_preference_does_not_select_request_view(self):
        self.rows[0]['preferred_view']='description'
        out,_,_=self.run_projection()
        self.assertIn(self.rows[0]['summary'],out[1]['content'])

    def test_missing_from_history_does_not_force_inclusion(self):
        self.labels[1]['message_id']='other'
        out,_,audit=self.run_projection()
        self.assertEqual(out,self.messages);self.assertEqual(audit['rows'][0]['status'],'not_selected_by_history')

    def test_off_restores_original_after_previous_projection(self):
        self.run_projection()
        out,_,_=self.run_projection(projection.LEGACY_CONFIG)
        self.assertEqual(out,self.messages)

    def test_stale_revision_rejects_without_partial_mutation(self):
        config=selection(self.rows);self.rows[0]['summary']='Changed after selection'
        before=deepcopy((self.messages,self.labels))
        with self.assertRaisesRegex(ValueError,'changed'):self.run_projection(config)
        self.assertEqual((self.messages,self.labels),before)

    def test_duplicate_source_id_rejects(self):
        config=selection(self.rows);self.rows.append(deepcopy(self.rows[0]))
        with self.assertRaisesRegex(ValueError,'ambiguous'):self.run_projection(config)

    def test_missing_source_rejects(self):
        config=selection(self.rows);self.rows.clear()
        with self.assertRaisesRegex(ValueError,'missing'):self.run_projection(config)

    def test_actual_emitted_text_or_role_mismatch_rejects(self):
        for field,value in [('content','Different rendered text'),('role','user')]:
            with self.subTest(field=field):
                old=deepcopy(self.messages);self.messages[1][field]=value
                with self.assertRaisesRegex(ValueError,'differs'):self.run_projection()
                self.messages=old

    def test_user_system_and_protected_sources_reject(self):
        changes=[{'role':'user'},{'role':'system'},{'pinned':True},{'important':True}]
        changes += [dict(Exemption=value) for value in ('Init','Handoff','Special','PinnedInfo','Pinned','Important')]
        changes += [dict(context_policy={'protect_'+kind:True}) for kind in ('clear','delete','compaction','eviction')]
        for change in changes:
            with self.subTest(change=change):
                self.rows=[dict(message(),**change)]
                with self.assertRaisesRegex(ValueError,'preserves'):self.run_projection(policy_mode='explicit')

    def test_legacy_ignores_inactive_explicit_protection(self):
        self.rows[0]['context_policy']={'protect_delete':True}
        self.assertEqual(self.run_projection()[2]['projected_occurrences'],1)

    def test_nontext_original_rejects(self):
        self.rows[0]['content']=dict(type='image',data='not-an-image')
        with self.assertRaisesRegex(ValueError,'text original'):self.run_projection()

    def test_missing_empty_and_invalid_metadata_reject(self):
        for value in (None,'',[],42,'x'*16001):
            with self.subTest(value_type=type(value).__name__):
                self.rows=[message()]
                if value is None:del self.rows[0]['summary']
                else:self.rows[0]['summary']=value
                with self.assertRaises(ValueError):self.run_projection()

    def test_projection_budget_includes_reference_overhead(self):
        with patch.object(projection,'MAX_PROJECTED_BYTES',10):
            with self.assertRaisesRegex(ValueError,'128KiB'):self.run_projection()

    def test_all_or_nothing_multiple_selected_rows(self):
        self.rows.append(message('two'));config=selection(self.rows);self.rows[1]['summary']='stale'
        before=deepcopy(self.messages)
        with self.assertRaisesRegex(ValueError,'changed'):self.run_projection(config)
        self.assertEqual(self.messages,before)

    def test_cancellation_at_every_boundary_preserves_inputs(self):
        for stop in (1,2,3):
            with self.subTest(stop=stop):
                count=[0];before=deepcopy((self.messages,self.labels,self.rows))
                def check():
                    count[0]+=1
                    if count[0]==stop:raise WorkCancelled('fixture cancellation')
                with self.assertRaises(WorkCancelled):self.run_projection(check=check)
                self.assertEqual((self.messages,self.labels,self.rows),before)

    def test_retained_responses_rejects_explicitly(self):
        with self.assertRaisesRegex(ValueError,'adaptive Responses'):self.run_projection(full_context=False)

    def test_unresolved_command_outcomes_reject(self):
        self.rows[0]['response_origin']={'tracked':True}
        good=dict(routing_state='closed',coverage='complete',counts={},proposals={})
        bad=[dict(good,routing_state='open'),dict(good,coverage='partial'),{}]
        bad += [dict(good,counts={key:1}) for key in ('pending','missing','unknown','failed','blocked','cancelled')]
        bad += [dict(good,proposals={key:1}) for key in ('held_count','rejected_count','suppressed_count')]
        for state in bad:
            with self.subTest(state=state):
                with self.assertRaisesRegex(ValueError,'unresolved'):self.run_projection(completion=lambda _:state)
        self.assertEqual(self.run_projection(completion=lambda _:good)[2]['projected_occurrences'],1)

    def test_tracked_sources_require_authority(self):
        self.rows[0]['response_origin']={'tracked':True}
        with self.assertRaisesRegex(ValueError,'authority'):self.run_projection()

    def test_empty_recorded_origin_cannot_bypass_completion(self):
        self.rows[0]['response_origin']={}
        with self.assertRaisesRegex(ValueError,'authority'):self.run_projection()

    def test_response_adapter_uses_direct_controller_result_and_exact_origin(self):
        from aurora_delivery_receipts import bind_response_origin
        # Bind through the same public origin helper used at runtime.
        origin=dict(schema='aurora.response-origin.v1',inference_request_id='turn-'+'a'*32,task_id='task-one',request_phase='responded',request_started=True)
        self.rows=bind_response_origin(self.rows,origin)
        calls=[]
        runtime=SimpleNamespace(TASK_CONTINUATION=SimpleNamespace(response_command_completion=lambda *args:calls.append(args) or {'routing_state':'closed'}))
        self.assertEqual(projection.response_completion(runtime,self.rows[0]),{'routing_state':'closed'})
        self.assertEqual(calls,[('task-one','turn-'+'a'*32)])
        self.rows[0]['content']['text']='edited'
        with self.assertRaisesRegex(ValueError,'origin'):projection.response_completion(runtime,self.rows[0])

    def test_config_validation_and_shared_coercion(self):
        value=selection(self.rows)
        self.assertEqual(coerce_setting_value('context.card_projection',value),projection.normalize_projection(value))
        cases=['[]','{}','{"mode":"off","items":[]}','{"mode":"off","mode":"off"}',
               json.dumps(dict(mode='selected',items=[])),'x'*12001]
        item=json.loads(value)['items'][0]
        cases += [json.dumps(dict(mode='selected',items=[dict(item,**change)])) for change in
                  ({'view':'preferred'},{'revision':'stale'},{'message_id':'path/file'},{'extra':True})]
        cases += [json.dumps(dict(mode='selected',items=[item,item]))]
        for case in cases:
            with self.subTest(case=case[:60]):
                with self.assertRaises(ValueError):projection.normalize_projection(case)

    def test_dispatch_rechecks_transport_before_provider(self):
        source=Path(__file__).resolve().parents[1]/'aurora2.py'
        node=next(n for n in ast.parse(source.read_text(encoding='utf-8')).body if isinstance(n,ast.FunctionDef) and n.name=='post_openai_turn_request')
        helper=next(n for n in ast.parse(source.read_text(encoding='utf-8')).body if isinstance(n,ast.FunctionDef) and n.name=='current_turn_auth_mode')
        scope=dict(MODEL_WORK=SimpleNamespace(current=lambda:None),current_delivery=lambda:None,AUTH_MODE='api_key',MODEL_TRANSPORT='responses',ResponsesReasoningError=ValueError)
        exec(compile(ast.Module(body=[helper,node],type_ignores=[]),str(source),'exec'),scope)
        with self.assertRaisesRegex(ValueError,'transport changed'):
            scope['post_openai_turn_request']({},current_messages=[],card_projection_enabled=True)


if __name__=='__main__':unittest.main()
