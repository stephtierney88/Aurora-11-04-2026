"""No provider/worker/UI: explicit agent declarations and local metadata only."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aurora_agent_manifest import SCHEMA, MAX_BYTES, parse_agent_manifest, preview_agent_manifest
from aurora_execution_history import HistoryError


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='aurora-agent-manifest-213-')
        self.root = Path(self.temp.name)
        self.card = dict(schema=SCHEMA, agent_id='agent-a', project_id='project-a', environment_id='env-a',
            private_root=str(self.root/'agent-a'), billing=dict(provider='none',route='offline',credential_ref=None),
            shared_resources=[])

    def tearDown(self):
        self.temp.cleanup()
        self.assertFalse(self.root.exists())

    def wire(self, card=None):
        return json.dumps(self.card if card is None else card).encode()

    def peer(self):
        card=deepcopy(self.card);card.update(agent_id='agent-b',environment_id='env-b',private_root=str(self.root/'agent-b'))
        return card

    def codes(self, result, field='conflicts'):
        return {x['code'] for x in result[field]}

    def test_offline_preview_is_inert_and_derives_separate_paths(self):
        before=list(self.root.iterdir());wire=self.wire()
        with patch('pathlib.Path.mkdir',side_effect=AssertionError('no mkdir')), patch('builtins.open',side_effect=AssertionError('no content reads')):
            result=preview_agent_manifest(wire)
        self.assertEqual(result['status'],'compatible');self.assertEqual(before,list(self.root.iterdir()))
        self.assertEqual(len(set(result['paths'].values())),3)
        self.assertEqual(result['source_sha256'],hashlib.sha256(wire).hexdigest())
        self.assertEqual(result['ownership'],'not_acquired');self.assertEqual(result['provider_access'],'not_checked')
        self.assertEqual(result['execution_authority'],'not_granted')
        result['manifest']['agent_id']='changed';self.assertEqual(parse_agent_manifest(wire)['agent_id'],'agent-a')

    def test_routes_are_explicit_references_and_not_account_checks(self):
        for route,reference in [('api_key','api-key:primary'),('chatgpt_subscription','oauth-session:primary')]:
            self.card['billing']=dict(provider='openai',route=route,credential_ref=reference)
            self.assertEqual(preview_agent_manifest(self.wire())['provider_access'],'not_checked')

    def test_unknown_routes_credential_values_and_extra_fields_reject(self):
        bad=[dict(provider='openai',route='auto',credential_ref='api-key:primary'),
             dict(provider='openai',route='api_key',credential_ref='oauth-session:primary'),
             dict(provider='other',route='api_key',credential_ref='api-key:primary'),
             dict(provider='openai',route='api_key',credential_ref='sk-not-a-real-key'),
             dict(provider='openai',route='api_key',credential_ref='api-key:sk-fake'),
             dict(provider='none',route='offline',credential_ref='api-key:primary'),
             dict(provider='openai',route='api_key',credential_ref='api-key:primary',api_key='fixture')]
        for billing in bad:
            with self.subTest(billing=billing):
                self.card['billing']=billing
                with self.assertRaises(ValueError):parse_agent_manifest(self.wire())

    def test_strict_schema_duplicates_and_bounds(self):
        for raw in [b'{}',b'[]',b'{}'+b' '*MAX_BYTES,self.wire().replace(b'"schema":',b'"schema":"other","schema":'),
                    self.wire(dict(self.card,secret='fixture')), self.wire(dict(self.card,schema='future'))]:
            with self.subTest(raw=raw[:20]),self.assertRaises(ValueError):parse_agent_manifest(raw)
        with self.assertRaises(ValueError):parse_agent_manifest(self.wire().decode())

    def test_invalid_identity_and_resource_contracts(self):
        for update in [dict(agent_id=' spaces '),dict(environment_id='x'*101),dict(shared_resources=[{'resource_id':'x','access':'execute'}]),
                       dict(shared_resources=[{'resource_id':'x','access':'read'}]*2),dict(shared_resources=[{}]*33)]:
            with self.subTest(update=update),self.assertRaises(ValueError):parse_agent_manifest(self.wire(dict(self.card,**update)))

    def test_root_overlap_in_both_directions_and_exact_alias(self):
        peer=self.peer()
        for path in [self.root/'agent-a',self.root/'agent-a'/'child',self.root]:
            peer['private_root']=str(path)
            self.assertIn('private_roots_overlap',self.codes(preview_agent_manifest(self.wire(),peers=[self.wire(peer)])))
        peer['private_root']=str(self.root/'agent-ab')
        self.assertEqual(preview_agent_manifest(self.wire(),peers=[self.wire(peer)])['status'],'compatible')
        if os.name=='nt':
            peer['private_root']=self.card['private_root'].upper().replace('\\','/')
            self.assertIn('private_roots_overlap',self.codes(preview_agent_manifest(self.wire(),peers=[self.wire(peer)])))

    def test_reserved_runtime_and_admission_roots_cannot_be_reused(self):
        for path in [self.root,self.root/'agent-a',self.root/'agent-a'/'ledger']:
            result=preview_agent_manifest(self.wire(),reserved_roots=[str(path)])
            self.assertEqual(result['status'],'blocked')
            self.assertIn('private_root_overlaps_reserved_root',self.codes(result))

    def test_same_agent_identity_blocks_but_same_project_is_allowed(self):
        peer=self.peer();peer['agent_id']='agent-a'
        self.assertIn('agent_id_already_declared',self.codes(preview_agent_manifest(self.wire(),peers=[self.wire(peer)])))
        peer['agent_id']='agent-b';self.assertEqual(preview_agent_manifest(self.wire(),peers=[self.wire(peer)])['status'],'compatible')

    def test_shared_environment_account_and_write_are_explicit_warnings(self):
        self.card['billing']=dict(provider='openai',route='chatgpt_subscription',credential_ref='oauth-session:shared')
        self.card['shared_resources']=[dict(resource_id='repo-a',access='write')]
        peer=self.peer();peer['environment_id']='env-a';peer['shared_resources'][0]['access']='read'
        result=preview_agent_manifest(self.wire(),peers=[self.wire(peer)])
        self.assertEqual(result['status'],'compatible')
        self.assertEqual(self.codes(result,'warnings'),{'shared_environment_requires_input_owner',
            'shared_credential_requires_broker_and_usage_coordination','shared_write_requires_coordination'})

    def test_read_only_shared_resources_do_not_gain_write_permission(self):
        self.card['shared_resources']=[dict(resource_id='guide',access='read')];peer=self.peer()
        result=preview_agent_manifest(self.wire(),peers=[self.wire(peer)])
        self.assertEqual(result['warnings'],[]);self.assertEqual(result['execution_authority'],'not_granted')

    def test_existing_roots_are_not_claimed_or_read(self):
        path=Path(self.card['private_root']);path.mkdir();(path/'private.txt').write_text('fixture')
        result=preview_agent_manifest(self.wire())
        self.assertIn('existing_directory_ownership_not_checked',self.codes(result,'warnings'))
        self.assertEqual((path/'private.txt').read_text(),'fixture')

    def test_parent_and_child_files_or_reparse_points_block(self):
        path=Path(self.card['private_root']);path.mkdir();(path/'queue').write_text('existing evidence')
        self.assertEqual(preview_agent_manifest(self.wire())['status'],'blocked')
        self.assertEqual((path/'queue').read_text(),'existing evidence')
        peer=self.peer();peer['private_root']=str(path/'queue'/'child')
        self.assertEqual(preview_agent_manifest(self.wire(peer))['status'],'blocked')
        with patch('aurora_agent_manifest.ordinary',side_effect=HistoryError('unsafe_path')):
            self.assertEqual(preview_agent_manifest(self.wire())['status'],'blocked')

    def test_unreadable_metadata_blocks_without_deleting(self):
        with patch('aurora_agent_manifest.ordinary',side_effect=PermissionError('fixture')):
            self.assertIn('path_metadata_unavailable_or_unsafe',self.codes(preview_agent_manifest(self.wire())))

    def test_resolved_local_aliases_are_compared_not_only_spellings(self):
        peer=self.peer();canonical=self.root/'physical'
        with patch('pathlib.Path.resolve',return_value=canonical):
            self.assertIn('private_roots_overlap',self.codes(preview_agent_manifest(self.wire(),peers=[self.wire(peer)])))

    @unittest.skipUnless(os.name=='nt','Windows drive classification')
    def test_mapped_remote_drive_stops_before_metadata_reads(self):
        with patch('ctypes.windll.kernel32.GetDriveTypeW',return_value=4),patch('aurora_agent_manifest.ordinary',side_effect=AssertionError('no remote reads')):
            self.assertEqual(preview_agent_manifest(self.wire())['status'],'blocked')

    def test_cancellation_propagates_even_during_metadata_inspection(self):
        count=0
        def cancel():
            nonlocal count
            count+=1
            if count==3:raise ValueError('cancelled by caller')
        with self.assertRaisesRegex(ValueError,'cancelled by caller'):preview_agent_manifest(self.wire(),check=cancel)
        self.assertEqual(list(self.root.iterdir()),[])

    def test_invalid_or_excessive_peer_coverage_cannot_claim_success(self):
        peer=self.wire(self.peer())
        for peers in [[peer]*33,[peer,peer],[b'{}'],iter([peer])]:
            with self.assertRaises(ValueError):preview_agent_manifest(self.wire(),peers=peers)
        with self.assertRaises(ValueError):preview_agent_manifest(self.wire(),reserved_roots=['x']*33)

    def test_relative_network_traversal_and_device_spellings_reject(self):
        paths=['relative',str(Path(self.card['private_root']).anchor),str(self.root)+'/../other',str(self.root)+'/\ud800']
        if os.name=='nt':paths += ['C:relative','\\\\server\\share\\agent','\\\\?\\C:\\agent',
            'C:\\agents\\NUL','C:\\agents\\name:stream','C:\\agents\\AGENT~1','C:\\agents\\name.','C:\\agents\\name ']
        for value in paths:
            with self.subTest(value=value),self.assertRaises(ValueError):parse_agent_manifest(self.wire(dict(self.card,private_root=value)))

    def test_peer_named_candidate_does_not_change_candidate_ownership_warning(self):
        peer=self.peer();peer['agent_id']='candidate';Path(peer['private_root']).mkdir()
        self.assertNotIn('existing_directory_ownership_not_checked',self.codes(preview_agent_manifest(self.wire(),peers=[self.wire(peer)]),'warnings'))


if __name__=='__main__':unittest.main()
