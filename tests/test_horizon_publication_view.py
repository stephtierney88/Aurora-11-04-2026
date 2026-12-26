"""Reviewed choices and exact mutation evidence for the GUI publication action."""
import copy
import unittest

import test_horizon_draft_selection as fixture
from aurora_control_plane import mutation_admission_id, mutation_command_digest
from aurora_horizon_draft_selection import reviewed_publication, publication_receipt
from aurora_horizon_publication import publish_horizon_selection
from aurora_goal_store import MEMORY_RESULT_SCHEMA


class PublicationViewTests(unittest.TestCase):
    def setUp(self):
        self.base=fixture.DraftSelectionTests();self.base.setUp()
        self.manifest=self.base.choose()
        self.candidate=reviewed_publication(self.base.choices,self.manifest,self.base.view(self.manifest,0,1))
        self.identity=dict(client_id='panel-test',request_id='request-198',message_id='message-198')

    def receipt(self):
        b=self.base.base.base
        p=publish_horizon_selection(b.stores,b.ledger,b.projection,self.candidate['draft']['source_version'],self.manifest,
            effective_sync='legacy',recording='record',expected_draft_digest=self.candidate['draft']['draft_digest'])
        result=dict(schema_version=MEMORY_RESULT_SCHEMA,command='APPLY_HORIZON_REFRESH',success=True,
            changed=p['changed'],effect_status='applied' if p['changed'] else 'unchanged',
            persistence={'saved':False},readback=p,before={'version':p['before_snapshot_version']},
            after={'version':p['after_snapshot_version']})
        return dict(self.identity,event='command_result',terminal=True,memory_command_results=[result],
            mutation_admission_id=mutation_admission_id(self.identity['client_id'],self.identity['request_id']),
            command_digest=mutation_command_digest(self.candidate['command']))

    def test_full_choices_survive_short_display_and_are_copied(self):
        self.assertEqual(len(self.candidate['draft']['entries']),1)
        self.assertEqual(len(self.candidate['manifest']['horizons']['immediate']['current']),2)
        self.manifest['horizons']['immediate']['current'].clear()
        self.assertEqual(len(self.candidate['manifest']['horizons']['immediate']['current']),2)
        self.assertTrue(self.candidate['command'].startswith('APPLY_HORIZON_REFRESH('))

    def test_modified_choices_cannot_create_candidate(self):
        page=self.base.view(self.manifest)
        self.base.choices.choose([1],False)
        with self.assertRaises(ValueError):reviewed_publication(self.base.choices,self.manifest,page)

    def test_success_binds_full_manifest_and_receipt(self):
        receipt=self.receipt();out=publication_receipt(receipt,self.candidate,self.identity)
        self.assertEqual(out['state'],'applied');self.assertFalse(out['result']['persistence']['saved'])
        out['result'].clear();self.assertTrue(receipt['memory_command_results'][0]['success'])

    def test_noop_has_equal_versions_and_no_new_ids(self):
        self.base.reset();self.base.choices.choose([0,1],True);self.base.choices.choose([2],False)
        self.manifest=self.base.choices.manifest({'immediate'})
        self.candidate=reviewed_publication(self.base.choices,self.manifest,self.base.view(self.manifest))
        out=publication_receipt(self.receipt(),self.candidate,self.identity)
        self.assertEqual(out['state'],'unchanged');self.assertEqual(out['result']['readback']['horizons'],{})

    def test_envelope_mismatch_or_timeout_never_confirms_success(self):
        receipt=self.receipt()
        for key,value in [('client_id','other'),('request_id','other'),('message_id','other'),
                ('mutation_admission_id','other'),('command_digest','f'*64),('terminal',False),('event','other')]:
            bad=copy.deepcopy(receipt);bad[key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):publication_receipt(bad,self.candidate,self.identity)
        with self.assertRaises(ValueError):publication_receipt(dict(terminal=False,reason='timeout'),self.candidate,self.identity)

    def test_draft_source_policy_and_version_mismatch_reject(self):
        good=self.receipt()
        for key,value in [('source_version','sha256:'+'f'*64),('draft_digest','f'*64),('before_snapshot_version','f'*64),
                ('after_snapshot_version','invalid'),('durable',True),('recording','off'),('effective_sync','preserve')]:
            bad=copy.deepcopy(good);bad['memory_command_results'][0]['readback'][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):publication_receipt(bad,self.candidate,self.identity)

    def test_wrong_count_retained_id_and_new_id_reject(self):
        good=self.receipt()
        for change in [dict(counts={}),dict(retained_ids=[]),dict(removed_ids=[]),dict(new_ids=[]),
                dict(new_ids=[self.manifest['horizons']['immediate']['current'][0]['entry_id']]),
                dict(new_ids=['bad']),dict(identity_changed=False),dict(text_changed=1)]:
            bad=copy.deepcopy(good);bad['memory_command_results'][0]['readback']['horizons']['immediate'].update(change)
            with self.subTest(change=change),self.assertRaises(ValueError):publication_receipt(bad,self.candidate,self.identity)

    def test_failure_is_distinct_from_uncertainty_and_bad_failure(self):
        receipt=self.receipt();r=receipt['memory_command_results'][0]
        r.update(success=False,changed=False,effect_status='not_started',reason='stale selection');r.pop('readback')
        self.assertEqual(publication_receipt(receipt,self.candidate,self.identity)['state'],'rejected')
        r.update(changed=None,effect_status='failed_uncertain')
        self.assertEqual(publication_receipt(receipt,self.candidate,self.identity)['state'],'uncertain')
        r['changed']=False
        with self.assertRaises(ValueError):publication_receipt(receipt,self.candidate,self.identity)

    def test_persistence_and_effect_flags_cannot_overstate_result(self):
        good=self.receipt()
        for change in [dict(persistence={'saved':True}),dict(changed=False),dict(effect_status='unchanged'),dict(before={'version':'f'*64})]:
            bad=copy.deepcopy(good);bad['memory_command_results'][0].update(change)
            with self.subTest(change=change),self.assertRaises(ValueError):publication_receipt(bad,self.candidate,self.identity)

    def test_duplicate_success_is_same_historical_evidence(self):
        receipt=self.receipt();receipt.update(duplicate_suppressed=True,replayed=False)
        self.assertEqual(publication_receipt(receipt,self.candidate,self.identity)['state'],'applied')

    def test_ambiguous_or_malformed_results_reject(self):
        good=self.receipt()
        for results in [[],None,[None],good['memory_command_results']*2]:
            bad=copy.deepcopy(good);bad['memory_command_results']=results
            with self.assertRaises(ValueError):publication_receipt(bad,self.candidate,self.identity)


if __name__=='__main__':unittest.main()
