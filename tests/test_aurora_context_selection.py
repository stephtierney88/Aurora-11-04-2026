import copy
import ast
import json
import tempfile
import unittest
from pathlib import Path

from aurora_context_selection import history_selection, attachment_selection, annotate_wire, format_selection, MAX_DETAILS, generated_selection
from aurora_context_accounting import RequestAccounting, inspect_payload, source_manifest, format_accounting_details
from aurora_summary_context import SummaryWorkspace
import aurora_message_policy


def entry(identity,**policy):
    return dict(message_id=identity,role='user',Exemption='None',content=dict(type='text',text='private-body-'+identity),context_policy=policy)


def audit(entries,before=None,marks=None,init=None,sources=None,mode='explicit'):
    before=entries if before is None else before;marks=before if marks is None else marks;init=marks if init is None else init
    sources=[dict(message_id=row['message_id'],component='history') for row in init] if sources is None else sources
    return history_selection(dict(history_store=entries,selection_config=dict(message_policy=mode,max_text_messages=2,max_image_messages=1),
                                  selection_captured_at_epoch=100),before,marks,init,sources)


class SelectionTests(unittest.TestCase):
    def test_generated_reasons_and_actual_assembly_are_distinct(self):
        sources=[dict(component='retrieval',content_digest='abc',position=2)]
        decisions=dict(working_memory=dict(enabled=False,reason='snapshot_disabled'),retrieval=dict(reason='review',message='private source'),
            command_readbacks=dict(reason='request_budget_excludes_pending',remaining_pending=2,error='private error'),
            task_objective=dict(reason='continuation_not_bounded'),prompt_inclusion=dict(reason='activation_or_offline_proof_gate'))
        generated=generated_selection(sources,decisions);rows={row['component']:row for row in generated['rows']}
        self.assertEqual(rows['working_memory']['reason'],'snapshot_disabled')
        self.assertEqual(rows['retrieval']['reason'],'included');self.assertEqual(rows['retrieval']['generator_reason'],'review')
        self.assertEqual(rows['command_readbacks']['remaining_pending'],2)
        self.assertNotIn('private',json.dumps(generated))
        observed=annotate_wire(dict(generated=generated),dict(rows=[dict(component='retrieval')]))
        self.assertEqual(observed['generated']['rows'][2]['wire_status'],'observed_in_wire_payload')
        self.assertIn('snapshot_disabled',format_selection(observed))

    def test_generated_failure_and_inherited_wire_remain_unknown(self):
        selection=dict(generated=generated_selection([],dict(retrieval=dict(reason='error contains private text'))))
        self.assertEqual(selection['generated']['rows'][2]['reason'],'unknown_generator_reason')
        for wire,failed,expected in ((None,False,'wire_not_observed'),({},True,'unknown_wire_accounting_failed'),
                                    (dict(rows=[],inherited_context_unknown=True),False,'not_in_wire_delta_inherited_unknown')):
            self.assertEqual(annotate_wire(selection,wire,failed=failed)['generated']['rows'][0]['wire_status'],expected)

    def test_runtime_selector_uses_captured_configuration(self):
        source=ast.parse((Path(__file__).resolve().parents[1]/'aurora2.py').read_text(encoding='utf-8'))
        node=next(node for node in source.body if isinstance(node,ast.FunctionDef) and node.name=='_select_recent_prompt_history_from_store')
        namespace=dict(MESSAGE_POLICY_MODE='explicit',MAX_TEXT_CONTEXT_MESSAGES=999,MAX_IMAGE_CONTEXT_MESSAGES=999,
                       message_policy=aurora_message_policy,prompt_history_entry=lambda row:row)
        exec(compile(ast.Module(body=[node],type_ignores=[]),'selector','exec'),namespace)
        rows=[entry('a',inclusion='always'),entry('b',inclusion='exclude')]
        select=namespace[node.name]
        self.assertEqual([row['message_id'] for row in select(rows,dict(message_policy='legacy',max_text_messages=1,max_image_messages=0))],['b'])
        self.assertEqual([row['message_id'] for row in select(rows,dict(message_policy='explicit',max_text_messages=1,max_image_messages=0))],['a'])

    def test_protected_old_row_is_not_claimed_included(self):
        old=entry('old');old['Exemption']='Pinned';new=entry('new')
        result=audit([old,new],before=[new]);row=result['rows'][0]
        self.assertEqual(row['reason'],'outside_text_recency_window')
        self.assertTrue(row['protection']['clear']);self.assertTrue(row['protection']['compaction'])
        self.assertEqual(row['assembled_occurrences'],0)
        self.assertNotIn('private-body',json.dumps(result))

    def test_explicit_always_exclude_and_legacy(self):
        rows=[entry('always',inclusion='always',placement='prefix'),entry('exclude',inclusion='exclude')]
        result=audit(rows,before=rows[:1]);self.assertEqual(result['reason_counts'],{'explicit_always':1,'message_policy_exclude':1})
        self.assertEqual(result['rows'][0]['placement'],'prefix')
        legacy=audit(rows,mode='legacy');self.assertEqual(legacy['reason_counts'],{'recent_text_window':2})

    def test_marks_init_and_packer_stages_have_distinct_reasons(self):
        rows=[entry(name) for name in ('mark','init','packer','ok')]
        result=audit(rows,marks=rows[1:],init=rows[2:],sources=[dict(message_id='ok',component='history_prefix')])
        self.assertEqual([row['reason'] for row in result['rows']],['context_mark_omission','exact_init_copy_already_in_system','not_emitted_by_history_packer','recent_text_window'])

    def test_bounded_detail_aggregate_coverage_and_immutability(self):
        rows=[entry('m'+str(index)) for index in range(400)];before=copy.deepcopy(rows)
        result=audit(rows,before=rows[-2:])
        self.assertEqual(rows,before);self.assertEqual(len(result['rows']),MAX_DETAILS)
        self.assertEqual(result['rows_omitted'],400-MAX_DETAILS)
        self.assertEqual(sum(result['reason_counts'].values()),400)
        self.assertTrue(any(row['message_id']=='m399' for row in result['rows']))

    def test_unknown_identity_and_unsupported_kind_disclosed(self):
        value=entry('bad');value['message_id']='';other=entry('other');other['content']['type']='unknown'
        result=audit([value,other],before=[])
        self.assertEqual(result['identity_unknown_count'],1)
        self.assertEqual(result['reason_counts'],{'identity_unknown':1,'unsupported_history_type':1})

    def test_many_old_pins_do_not_hide_selected_row_details(self):
        rows=[entry('p'+str(index)) for index in range(400)]
        for row in rows:row['Exemption']='Pinned'
        result=audit(rows,before=rows[-1:])
        self.assertTrue(any(row['message_id']=='p399' for row in result['rows']))

    def test_attachment_metadata_has_no_body_and_separate_scope(self):
        state=dict(records=[dict(id='a',digest='1'*64),dict(id='b',digest='2'*64),dict(id='c',digest='3'*64)],
                   bindings={'b':'pinned','c':'command:example'})
        result=attachment_selection(state)
        self.assertEqual(result['reason_counts'],{'reference_only':1,'explicit_pinned_attachment':1,'destination_not_in_attachment_stage':1})
        self.assertIn('Init recipes',result['scope'])

    def test_attachment_loader_returns_same_payload_and_frozen_audit(self):
        with tempfile.TemporaryDirectory(prefix='aurora-selection-') as folder:
            store=SummaryWorkspace(Path(folder));store.create('private body','sample')
            ordinary=store.attachments();observed={};self.assertEqual(store.attachments(observed),ordinary)
            self.assertEqual(observed['reason_counts'],{'reference_only':1});self.assertTrue(observed['workspace_version'])
            self.assertNotIn('private body',json.dumps(observed))

    def test_wire_states_are_not_provider_delivery_claims(self):
        selected=dict(history=audit([entry('a')]))
        before=copy.deepcopy(selected)
        self.assertEqual(annotate_wire(selected,None)['history']['rows'][0]['wire_status'],'wire_not_observed')
        for wire,expected in (({'rows':[]},'not_observed_in_wire_payload'),({'rows':[],'rows_omitted':1},'unknown_wire_detail_limit'),
                ({'rows':[{'component':'ambiguous_source'}]},'unknown_ambiguous_mapping'),
                ({'rows':[],'inherited_context_unknown':True},'not_in_wire_delta_inherited_unknown'),
                ({'rows':[{'message_id':'a','component':'current_input'}]},'observed_in_wire_payload')):
            result=annotate_wire(selected,wire)
            self.assertEqual(result['history']['rows'][0]['wire_status'],expected)
        self.assertEqual(selected,before)
        self.assertEqual(annotate_wire(selected,{},failed=True)['history']['rows'][0]['wire_status'],'unknown_wire_accounting_failed')

    def test_accounting_snapshot_and_human_details_include_frozen_selection(self):
        payload=dict(model='fixture',messages=[dict(role='user',content='private body')])
        sources=source_manifest(payload['messages'],{0:dict(component='history',message_id='a')})
        assembled=inspect_payload(payload,sources);assembled['selection']=dict(history=audit([entry('a')]))
        record=RequestAccounting(payload,request_id='test',assembled=assembled,sources=sources,limits='{"fixture":{"context_tokens":1000}}')
        record.attempt(payload);record.response(dict(model='other',usage=dict(input_tokens=5)))
        snapshot=record.snapshot();self.assertEqual(snapshot['assembled']['selection']['history']['rows'][0]['wire_status'],'observed_in_wire_payload')
        self.assertNotIn('selection',snapshot['prepared']);self.assertNotIn('selection',snapshot['wire'])
        self.assertFalse(snapshot['fullness']['capacity_provider_verified']);self.assertFalse(snapshot['fullness']['provider_model_matches_requested'])
        self.assertEqual(len(snapshot['fullness']['capacity_declaration_digest']),64)
        self.assertIn('protected against',format_accounting_details(dict(latest=snapshot)))
        snapshot['assembled']['selection']['history']['rows'].clear()
        self.assertEqual(len(record.snapshot()['assembled']['selection']['history']['rows']),1)
        self.assertNotIn('private body',json.dumps(record.snapshot()))

    def test_audit_error_formats_without_breaking_existing_detail_view(self):
        self.assertIn('evidence unavailable',format_selection(dict(attachments={'error':'ValueError'})))
        self.assertIn('Selection evidence unavailable',format_selection({'error':'ValueError'}))


if __name__=='__main__':unittest.main()
