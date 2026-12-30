"""Request-local exact generated-range replacement and full-history gates."""
import copy
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import aurora_horizon_context as service
import aurora_horizon_bundle as bundle
from aurora_settings_registry import coerce_setting_value, resolve_setting_definition
from aurora_default_profiles import PROFILE_FIELDS


class HorizonRequestTests(unittest.TestCase):
    def row(self):
        text='notes: keep\n**Pinned Immediate Actions:**\n- literal old\nmore notes: keep'
        start=text.index('**Pinned');end=text.index('more notes')
        return dict(message_id='runtime:pinned-information',Exemption='PinnedInfo',role='system',
            content=dict(type='text',text=text),token_count=99,
            horizon_span=service.pinned_horizon_span(text,start,end))

    def test_proven_range_preserves_unrelated_text_and_original_metadata(self):
        row=self.row();before=copy.deepcopy(row)
        other=dict(message_id='ordinary-pinned',Exemption='Pinned',content=dict(type='text',text=row['content']['text']))
        values,evidence=service.project_pinned_horizons([row,other])
        self.assertEqual(values[0]['content']['text'],'notes: keep\nmore notes: keep')
        self.assertIsNone(values[0]['token_count'])
        self.assertEqual(values[1],other)
        self.assertEqual(row,before)
        self.assertEqual(evidence[0]['removed_chars'],len(before['content']['text'])-len(values[0]['content']['text']))

    def test_edits_or_missing_proof_never_trigger_header_guessing(self):
        for mutate in (lambda r:r.pop('horizon_span'),
                       lambda r:r['content'].update(text=r['content']['text']+'edited'),
                       lambda r:r.update(message_id='wrong'),
                       lambda r:r['horizon_span'].update(start=-1),
                       lambda r:r['horizon_span'].update(start=True),
                       lambda r:r['horizon_span'].update(end=99999),
                       lambda r:r['horizon_span'].update(extra='not a known proof')):
            row=self.row();mutate(row);before=copy.deepcopy(row)
            with self.assertRaises(ValueError):service.project_pinned_horizons([row])
            self.assertEqual(row,before)

    def test_multiple_runtime_records_are_independently_proven(self):
        first=self.row();second=self.row()
        rows,evidence=service.project_pinned_horizons([first,second])
        self.assertEqual(len(evidence),2)
        self.assertEqual(rows[0]['content']['text'],rows[1]['content']['text'])
        second['horizon_span']['end']=-1
        with self.assertRaises(ValueError):service.project_pinned_horizons([first,second])
        self.assertIn('literal old',first['content']['text'])

    def test_empty_proven_range_does_not_delete_other_memory(self):
        row=self.row();text=row['content']['text'];row['horizon_span']=service.pinned_horizon_span(text,0,0)
        rows,evidence=service.project_pinned_horizons([row])
        self.assertEqual(rows[0]['content']['text'],text)
        self.assertEqual(evidence[0]['removed_chars'],0)

    def runtime(self):
        state=bundle.HorizonExtensionState(bundle.create_extension(near=[bundle.new_extension_entry('near action')]))
        return SimpleNamespace(SETTINGS_TRANSACTION_LOCK=threading.RLock(),GOAL_LOCK=threading.RLock(),
            agent_state=SimpleNamespace(horizon_extension=state),HORIZON_EXTENSION='enabled',
            build_horizon_extension_source=lambda:dict(goals_list=[],pinned_immediate_actions=['base action']))

    def test_legacy_does_not_read_source_or_require_full_history(self):
        class NoRuntime:pass
        result=service.prepare_horizon_request(NoRuntime(),'legacy',5,8000,full_context=False)
        self.assertEqual(result['messages'],[])
        self.assertEqual(result['audit']['reason'],'legacy_dual_source')

    def test_selected_context_freezes_source_and_omissions(self):
        runtime=self.runtime();old=runtime.agent_state.horizon_extension.export()
        result=service.prepare_horizon_request(runtime,'collapsed',1,8000,full_context=True)
        self.assertEqual(len(result['messages']),1)
        self.assertEqual(result['messages'][0]['role'],'system')
        self.assertIn('near action',result['messages'][0]['content'])
        self.assertEqual(runtime.agent_state.horizon_extension.export(),old)
        runtime.agent_state.horizon_extension=None
        self.assertIn('near action',result['messages'][0]['content'])
        self.assertFalse(result['audit']['assembled'])

    def test_responses_rejects_before_any_source_read(self):
        with self.assertRaisesRegex(ValueError,'full history'):
            service.prepare_horizon_request(None,'full',5,8000,full_context=False)

    def test_explicit_responses_policy_prepares_exact_identity_without_mutating_source(self):
        runtime=self.runtime();before=runtime.agent_state.horizon_extension.export()
        result=service.prepare_horizon_request(runtime,'collapsed',2,8000,full_context=False,
            responses_policy='fresh_chain_on_change')
        self.assertEqual(result['audit']['responses_policy'],'fresh_chain_on_change')
        self.assertEqual(len(service.horizon_request_identity(result)),64)
        self.assertEqual(runtime.agent_state.horizon_extension.export(),before)
        result['audit']['responses_transition']=dict(horizon_action='replace',fresh_chain=True)
        self.assertIn('Horizon transition: replace; fresh chain',service.format_horizon_request(result['audit']))

    def test_unknown_responses_policy_rejects_before_source_even_in_legacy(self):
        for mode in ('legacy','full'):
            with self.assertRaisesRegex(ValueError,'Unknown horizon Responses policy'):
                service.prepare_horizon_request(None,mode,5,8000,full_context=True,responses_policy='guess')

    def test_explicit_removal_keeps_policy_and_empty_identity(self):
        result=service.prepare_horizon_request(None,'legacy',5,8000,full_context=False,
            responses_policy='fresh_chain_on_change')
        self.assertEqual(service.horizon_request_identity(result),'')
        self.assertEqual(result['audit']['responses_policy'],'fresh_chain_on_change')

    def test_disabled_extension_and_missing_state_remain_stored_or_unknown(self):
        runtime=self.runtime();runtime.HORIZON_EXTENSION='off'
        result=service.prepare_horizon_request(runtime,'full',5,8000,full_context=True)
        self.assertNotIn('near action',result['messages'][0]['content'])
        self.assertEqual(result['audit']['omitted_by_disabled']['near'],1)
        runtime.agent_state.horizon_extension=None
        result=service.prepare_horizon_request(runtime,'full',5,8000,full_context=True)
        self.assertEqual(result['audit']['coverage']['near'],'not_recorded')
        self.assertIsNone(runtime.agent_state.horizon_extension)

    def test_cancel_propagates_without_source_or_history_mutation(self):
        runtime=self.runtime();before=runtime.agent_state.horizon_extension.export()
        def cancelled():raise RuntimeError('cancel')
        with self.assertRaisesRegex(RuntimeError,'cancel'):
            service.prepare_horizon_request(runtime,'full',5,8000,full_context=True,check_cancel=cancelled)
        self.assertEqual(runtime.agent_state.horizon_extension.export(),before)

    def test_inspector_reports_counts_without_claiming_provider_use(self):
        result=service.prepare_horizon_request(self.runtime(),'full',0,8000,full_context=True)
        text=service.format_horizon_request(result['audit'])
        self.assertIn('Shown 0',text);self.assertIn('Omitted by cap:',text)
        self.assertIn('not provider use',text)

    def test_settings_are_operator_only_and_separate_from_storage(self):
        for key,default in [('horizon_context','legacy'),('horizon_context_rows',5),('horizon_context_chars',8000)]:
            d=resolve_setting_definition('goals.'+key)
            self.assertEqual(d.compatibility_default,default);self.assertTrue(d.operator_only)
            self.assertEqual(PROFILE_FIELDS[key][1],'goals.'+key)
        for key,value in [('horizon_context','on'),('horizon_context_rows',33),('horizon_context_rows',True),('horizon_context_chars',0)]:
            with self.assertRaises(ValueError):coerce_setting_value('goals.'+key,value)

    def test_generated_explanations_add_horizons_only_when_observed(self):
        from aurora_context_selection import generated_selection
        legacy=generated_selection([], {})
        self.assertNotIn('horizon_context',[r['component'] for r in legacy['rows']])
        selected=generated_selection([dict(component='horizon_context')],
            dict(horizon_context=dict(enabled=True,reason='frozen_horizon_source')))
        row=next(r for r in selected['rows'] if r['component']=='horizon_context')
        self.assertEqual(row['reason'],'included')
        self.assertEqual(row['assembled_occurrences'],1)

    def test_request_audit_stays_single_authority_with_wire_counts(self):
        from aurora_context_accounting import RequestAccounting, inspect_payload, source_manifest
        payload=dict(model='fixture',messages=[dict(role='system',content='bounded horizon')])
        sources=source_manifest(payload['messages'],{0:dict(component='horizon_context')})
        assembled=inspect_payload(payload,sources)
        assembled['horizon_context']=dict(mode='full',source_version='frozen')
        before=copy.deepcopy(assembled)
        request=RequestAccounting(payload,request_id='fixture',sources=sources,assembled=assembled)
        request.attempt(payload);snapshot=request.snapshot()
        self.assertEqual(assembled,before)
        self.assertEqual(snapshot['assembled']['horizon_context'],before['horizon_context'])
        self.assertNotIn('horizon_context',snapshot['prepared'])
        self.assertNotIn('horizon_context',snapshot['wire'])
        self.assertEqual(snapshot['wire']['components']['horizon_context']['messages'],1)


if __name__=='__main__':unittest.main()
