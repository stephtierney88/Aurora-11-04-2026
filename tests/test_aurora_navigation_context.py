import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aurora_navigation_context import (DEFAULT_CONFIG, NavigationContextError, configuration_from_preview,
    format_navigation, normalize_navigation, prepare_navigation, navigation_preparation_audit, responses_navigation_identity)
from aurora_navigation_card import preview_workspace_navigation, preview_archive_navigation
from aurora_summary_context import SummaryWorkspace
from aurora_transcript_store import TranscriptStore
from aurora_transcript_archive import TranscriptArchive
from aurora_recording_gate import RecordingGate
from aurora_runtime_work import WorkCancelled
from aurora_settings_registry import coerce_setting_value, resolve_setting_definition
from aurora_settings_transactions import build_setting_command_invocation
from aurora_command_contracts import parse_setting_command_arguments
from aurora_context_accounting import RequestAccounting, source_manifest, inspect_payload
from aurora_context_selection import generated_selection


class NavigationContextTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='aurora-nav-context-');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.store=SummaryWorkspace(self.root/'workspace')
        self.records=[self.store.create('PRIVATE_BODY_'+str(i),'Map '+str(i),description='Discovery metadata '+str(i)) for i in range(3)]
        self.preview=preview_workspace_navigation(self.store,[r['id'] for r in self.records],options={'max_chars':32768,'max_tokens':8192})
        self.config=configuration_from_preview(self.preview)

    def files(self):return {str(p):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}

    def test_preparation_evidence_is_detached_and_does_not_read_source(self):
        before=self.files()
        with patch('aurora_navigation_context.preview_workspace_navigation',side_effect=AssertionError('read')):
            audit=navigation_preparation_audit(self.config)
        self.assertEqual(audit['status'],'preparing')
        self.assertFalse(audit['assembled'])
        self.assertEqual(audit['provider_use'],'unknown')
        self.assertEqual(audit['source'],self.preview['source'])
        audit['selection'].clear()
        self.assertEqual(navigation_preparation_audit(self.config)['selection'],sorted(r['id'] for r in self.records))
        self.assertEqual(before,self.files())

    def test_preparation_evidence_is_not_successful_preparation(self):
        for config in (DEFAULT_CONFIG,self.config):
            audit=navigation_preparation_audit(config)
            self.assertEqual(audit['reason'],'configuration_frozen')
            self.assertNotIn('coverage',audit)
            self.assertNotIn('text_sha256',audit)
        self.assertEqual(prepare_navigation(DEFAULT_CONFIG)['audit']['status'],'off')

    def changed(self,**values):return json.dumps(dict(json.loads(self.config),**values))

    def test_off_performs_no_source_access_even_with_retained_selection(self):
        before=self.files()
        with patch('aurora_navigation_context.preview_workspace_navigation',side_effect=AssertionError('read')):
            for config in (DEFAULT_CONFIG,self.changed(mode='off')):
                result=prepare_navigation(config,full_context=False)
                self.assertEqual(result['messages'],[]);self.assertEqual(result['audit']['status'],'off')
        self.assertEqual(before,self.files())

    def test_shared_setting_canonicalization_and_command_contract(self):
        value=coerce_setting_value('context.navigation',self.config)
        self.assertEqual(value,normalize_navigation(value))
        self.assertTrue(resolve_setting_definition('context.navigation').operator_only)
        self.assertEqual(parse_setting_command_arguments('SET_NAVIGATION_CONTEXT',[value]),value)
        self.assertIn('SET_NAVIGATION_CONTEXT',build_setting_command_invocation('context.navigation',value))
        self.assertEqual(parse_setting_command_arguments('SET_NAVIGATION_CONTEXT',[]),None)

    def test_invalid_configuration_rejects_without_io(self):
        source=json.loads(self.config)['source'];before=self.files()
        invalid=['{}','{"mode":"off","mode":"selected"}',self.changed(extra=True),self.changed(mode='automatic'),
            self.changed(selection=[]),self.changed(selection=[self.records[0]['id']]*2),self.changed(omission_policy='fallback'),
            self.changed(source=dict(source,version='bad')),self.changed(source=dict(source,location='relative/index.json')),
            self.changed(source=dict(source,kind='unknown')),self.changed(options={'max_cards':True})]
        for value in invalid:
            with self.subTest(value=value),self.assertRaises(ValueError):normalize_navigation(value)
        self.assertEqual(before,self.files())

    def test_workspace_exact_text_and_frozen_metadata_without_bodies(self):
        before=self.files();result=prepare_navigation(self.config)
        self.assertEqual(result['messages'],[dict(role='user',content=self.preview['text'])])
        self.assertEqual(result['audit']['text_sha256'],self.preview['text_sha256'])
        self.assertEqual(result['audit']['source'],self.preview['source']);self.assertFalse(result['audit']['assembled'])
        self.assertNotIn('PRIVATE_BODY',json.dumps(result));self.assertEqual(before,self.files())
        frozen=copy.deepcopy(result);self.store.create('new body','New source')
        with self.assertRaises(NavigationContextError) as raised:prepare_navigation(self.config)
        self.assertEqual(raised.exception.audit['reason'],'source_unavailable_or_changed');self.assertEqual(frozen,result)

    def test_archive_uses_metadata_authority_and_preserves_originals(self):
        store=TranscriptStore(self.root/'journal');store.append('fixture','test',dict(text='ARCHIVE_PRIVATE_BODY'))
        archive=TranscriptArchive(store.root);sid=archive.seal('fixture')['segment']['handle']['segment_id']
        preview=preview_archive_navigation(archive,'fixture',[sid]);config=configuration_from_preview(preview);before=self.files()
        with patch.object(TranscriptArchive,'read_segment',side_effect=AssertionError('body read')):
            result=prepare_navigation(config)
        self.assertEqual(result['messages'][0]['content'],preview['text']);self.assertEqual(before,self.files())
        self.assertNotIn('ARCHIVE_PRIVATE_BODY',json.dumps(result))

    def test_omission_is_strict_unless_explicitly_allowed(self):
        config=self.changed(options={'max_cards':1,'max_chars':32768,'max_tokens':8192})
        with self.assertRaises(NavigationContextError) as raised:prepare_navigation(config)
        self.assertEqual(raised.exception.audit['reason'],'selected_sources_omitted')
        result=prepare_navigation(json.dumps(dict(json.loads(config),omission_policy='allow')))
        self.assertEqual(result['audit']['coverage']['included'],1);self.assertEqual(result['audit']['coverage']['omitted'],2)
        self.assertIn('omitted 2',format_navigation(result['audit']))
        self.assertEqual(len(result['audit']['handles']),1)

    def test_header_and_zero_cards_reject_even_when_omissions_allowed(self):
        for options,reason in (({'max_tokens':1},'header_exceeds_budget'),
            ({'max_chars':self.preview['usage']['minimum_header_characters'],'max_tokens':8192},'no_cards_fit')):
            with self.subTest(reason=reason),self.assertRaises(NavigationContextError) as raised:
                prepare_navigation(self.changed(options=options,omission_policy='allow'))
            self.assertEqual(raised.exception.audit['reason'],reason)

    def test_cancel_propagates_and_keeps_bytes(self):
        before=self.files();calls=[]
        def cancel():
            calls.append(1)
            if len(calls)==5:raise WorkCancelled('fixture cancellation')
        with self.assertRaises(WorkCancelled):prepare_navigation(self.config,check=cancel)
        self.assertEqual(before,self.files())
        self.assertEqual(prepare_navigation(self.config)['audit']['status'],'prepared')

    def test_read_gate_contention_and_missing_guard_never_create_storage(self):
        before=self.files()
        with RecordingGate(self.store.root,exclusive=True):
            with self.assertRaises(NavigationContextError):prepare_navigation(self.config)
        self.assertEqual(before,self.files());(self.store.root/'recording.guard').unlink();before=self.files()
        with self.assertRaises(NavigationContextError):prepare_navigation(self.config)
        self.assertEqual(before,self.files())

    def test_responses_inherited_context_lane_rejects_without_read_or_fallback(self):
        with patch('aurora_navigation_context.preview_workspace_navigation',side_effect=AssertionError('read')):
            with self.assertRaises(NavigationContextError) as raised:prepare_navigation(self.config,full_context=False)
        self.assertEqual(raised.exception.audit['reason'],'requires_full_context_transport')

    def test_optional_responses_policy_keeps_exact_source_guards_and_legacy_encoding(self):
        self.assertEqual(normalize_navigation(self.changed(responses_policy='reject')),self.config)
        with self.assertRaises(ValueError):normalize_navigation(self.changed(responses_policy='guess'))
        value=self.changed(responses_policy='fresh_chain_on_change')
        prepared=prepare_navigation(value,full_context=False)
        self.assertEqual(prepared['messages'][0]['content'],self.preview['text'])
        self.assertEqual(len(responses_navigation_identity(prepared['audit'])),64)
        self.assertEqual(responses_navigation_identity(prepare_navigation('{"mode":"off","responses_policy":"fresh_chain_on_change"}')['audit']),'')
        self.store.create('new','Source changes')
        with self.assertRaises(NavigationContextError):prepare_navigation(value,full_context=False)

    def test_existing_accounting_counts_text_and_tracks_wire_separately(self):
        result=prepare_navigation(self.config);messages=[dict(role='system',content='Init'),*result['messages'],dict(role='user',content='Question')]
        labels={0:dict(component='base_system_including_init'),1:dict(component='navigation_card',source_id='nav-'+result['audit']['configuration_sha256']),2:dict(component='current_input')}
        manifest=source_manifest(messages,labels);payload=dict(model='fixture',messages=messages)
        assembled=inspect_payload(payload,manifest);assembled['navigation_context']=dict(result['audit'],assembled=True)
        assembled['selection']=dict(generated=generated_selection(manifest,{'navigation_card':{'reason':'selected_metadata'}}))
        ledger=RequestAccounting(payload,request_id='fixture',sources=manifest,assembled=assembled)
        before=ledger.snapshot();self.assertIn('navigation_card',before['assembled']['components'])
        row=next(r for r in before['assembled']['selection']['generated']['rows'] if r['component']=='navigation_card')
        self.assertEqual(row['wire_status'],'wire_not_observed')
        ledger.attempt(payload);after=ledger.snapshot()
        self.assertNotIn('navigation_context',after['prepared']);self.assertNotIn('navigation_context',after['wire'])
        row=next(r for r in after['assembled']['selection']['generated']['rows'] if r['component']=='navigation_card')
        self.assertEqual(row['wire_status'],'observed_in_wire_payload')
        self.assertNotIn(self.preview['text'],json.dumps(after));self.assertEqual(before['assembled']['navigation_context']['text_sha256'],self.preview['text_sha256'])


if __name__=='__main__':unittest.main()
