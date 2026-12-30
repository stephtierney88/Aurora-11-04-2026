"""Dormant G2 publication under caller-owned locks; no runtime or provider import."""
import copy
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import aurora_goal_store as tasks
import aurora_horizon_bundle as bundle
import aurora_horizon_publication as service
from aurora_horizon_identity import HORIZON_FIELDS, HorizonIdentityLedger
from aurora_horizon_provenance import make_write_evidence


class ExtensionPublicationTests(unittest.TestCase):
    def setUp(self):
        self.stores = {field: ['retained ' + h] for h, field in HORIZON_FIELDS.items()}
        self.ledger = HorizonIdentityLedger(self.stores)
        self.goal = tasks.Goal('Existing objective', id=1)
        self.task = dict(schema_version=tasks.IDENTITY_TASK_SCHEMA, state=dict(self.stores,
            goals_list=tasks.encode_goals([self.goal], include_identity=True),
            horizon_identity=self.ledger.export(), hierarchical_tasks=[[{'description': 'source'}]]))
        near = bundle.new_extension_entry('Next location', goal_uid=self.goal.uid,
            evidence=make_write_evidence('hierarchy', 'hierarchy_sync', actor='fixture309'))
        extra = bundle.new_extension_entry('Distant objective')
        self.state = bundle.HorizonExtensionState(bundle.create_extension(near=[near], extra_long=[extra]))
        self.policy = dict(enabled=True, recording='record', capacities=dict(near=6, extra_long=12),
                           settings_version='synthetic-settings-1')
        self.near_id = near['entry_id']; self.extra_id = extra['entry_id']
        self.original_task = copy.deepcopy(self.task)
        self.aliases = {field:id(values) for field,values in self.stores.items()}
        self.lock = tasks.GOAL_LOCK

    def snapshot(self):
        with self.lock:
            return service.horizon_extension_snapshot(self.task, self.state, self.policy)

    def mutate(self, operation, **kwargs):
        with self.lock:
            kwargs.setdefault('expected_snapshot_version', self.snapshot()['snapshot_version'])
            return service.publish_horizon_extension(self.task, self.state, self.policy,
                operation, actor='fixture309', **kwargs)

    def assert_base_preserved(self):
        self.assertEqual(self.task, self.original_task)
        self.assertEqual(self.aliases, {field:id(values) for field,values in self.stores.items()})
        self.assertEqual(self.task['state']['horizon_identity'], self.ledger.export())

    def test_all_operations_preserve_four_store_aliases_and_full_source(self):
        added=self.mutate(dict(kind='append',horizon='xlong',text='New detail',goal_uid=self.goal.uid))
        uid=added['changed_entry_ids'][0]
        self.assertEqual(added['native_horizon'],'extra_long')
        self.mutate(dict(kind='edit',entry_id=uid,text='Correction'))
        self.mutate(dict(kind='link',entry_id=uid,goal_uid=None))
        removed=self.mutate(dict(kind='delete',entry_id=uid))
        self.assertEqual(removed['removed_entry_ids'],[uid])
        self.mutate(dict(kind='clear',horizon='near'))
        self.assert_base_preserved()
        self.assertEqual(self.state.export()['rows']['near'],[])

    def test_edit_link_and_recording_off_preserve_origins_without_false_authorship(self):
        self.mutate(dict(kind='edit',entry_id=self.near_id,text='Corrected plan'))
        row=self.state.export()['rows']['near'][0]
        self.assertEqual(row['revision'],2)
        self.assertEqual(row['provenance']['origin']['kind'],'hierarchy')
        self.assertEqual(row['provenance']['last_content_write']['operation'],'edit')
        self.mutate(dict(kind='link',entry_id=self.near_id,goal_uid=None))
        row=self.state.export()['rows']['near'][0]
        self.assertEqual(row['provenance']['last_content_write']['operation'],'edit')
        self.assertEqual(row['provenance']['last_mutation']['operation'],'link')
        self.policy['recording']='off'
        self.mutate(dict(kind='edit',entry_id=self.near_id,text='Unattributed correction'))
        row=self.state.export()['rows']['near'][0]
        self.assertEqual(row['provenance']['origin']['kind'],'hierarchy')
        self.assertIsNone(row['provenance']['last_content_write'])
        self.assertIsNone(row['provenance']['last_mutation'])
        self.mutate(dict(kind='append',horizon='near',text='Unknown author'))
        self.assertNotIn('provenance',self.state.export()['rows']['near'][-1])

    def test_noop_keeps_ids_objects_revision_and_token_without_evidence_allocation(self):
        before=self.snapshot(); original=self.state._value
        with patch.object(service,'_fresh_id',side_effect=AssertionError('no ID')), \
             patch.object(service,'make_write_evidence',side_effect=AssertionError('no evidence')):
            result=self.mutate(dict(kind='edit',entry_id=self.near_id,text='Next location'))
            self.assertFalse(result['changed'])
            result=self.mutate(dict(kind='link',entry_id=self.near_id,goal_uid=self.goal.uid))
            self.assertFalse(result['changed'])
        self.assertIs(self.state._value,original)
        self.assertEqual(before,self.snapshot())

    def test_explicit_empty_differs_from_not_recorded_and_repeat_is_noop(self):
        self.state=bundle.HorizonExtensionState()
        first=self.mutate(dict(kind='clear',horizon='near'))
        self.assertTrue(first['changed']);self.assertEqual(first['changed_count'],0)
        self.assertEqual(first['coverage_before']['near'],'not_recorded')
        self.assertEqual(first['coverage_after']['near'],'recorded')
        again=self.mutate(dict(kind='clear',horizon='near'))
        self.assertFalse(again['changed']);self.assertEqual(again['extension_revision'],2)

    def test_disabled_read_keeps_rows_and_all_writes_reject(self):
        before=self.state.export(); self.policy['enabled']=False
        view=service.inspect_horizon_extension(self.task,self.state,self.policy,view='collapsed')
        self.assertEqual(view['source_count'],6)
        self.assertEqual(view['entries'][1]['native_horizon'],'near')
        for op in [dict(kind='clear',horizon='near'),dict(kind='append',horizon='near',text='new'),
                   dict(kind='edit',entry_id=self.near_id,text='new'),
                   dict(kind='link',entry_id=self.near_id,goal_uid=None),dict(kind='delete',entry_id=self.near_id)]:
            with self.subTest(op=op),self.assertRaisesRegex(ValueError,'disabled'):self.mutate(op)
        self.assertEqual(self.state.export(),before);self.assert_base_preserved()

    def test_capacity_shrink_never_evicts_and_allows_edits_links_and_removal(self):
        self.policy['capacities']['near']=0
        before=self.snapshot()
        with self.assertRaisesRegex(ValueError,'capacity'):
            self.mutate(dict(kind='append',horizon='near',text='over capacity'))
        self.assertEqual(before,self.snapshot())
        self.mutate(dict(kind='edit',entry_id=self.near_id,text='Allowed retained correction'))
        self.mutate(dict(kind='link',entry_id=self.near_id,goal_uid=None))
        self.assertEqual(len(self.state.export()['rows']['near']),1)
        self.mutate(dict(kind='delete',entry_id=self.near_id))
        self.assertEqual(self.state.export()['rows']['near'],[])

    def test_equal_text_rows_keep_distinct_identity_and_collapsed_edit_targets_native_id(self):
        added=self.mutate(dict(kind='append',horizon='near',text='Next location'))
        new_id=added['changed_entry_ids'][0]
        self.assertNotEqual(new_id,self.near_id)
        view=service.inspect_horizon_extension(self.task,self.state,self.policy,view='collapsed')
        row=next(r for r in view['entries'] if r['entry_id']==new_id)
        self.assertEqual((row['native_horizon'],row['display_horizon']),('near','short'))
        self.mutate(dict(kind='edit',entry_id=new_id,text='Only this plan'),expected_snapshot_version=view['snapshot_version'])
        self.assertEqual([r['text'] for r in self.state.export()['rows']['near']],['Next location','Only this plan'])
        self.assert_base_preserved()

    def test_complete_state_and_settings_identity_gate_even_noop(self):
        token=self.snapshot()['snapshot_version']
        mutations=[lambda:self.task['state']['notes'].append('other memory'),
                   lambda:self.task['state']['goals_list'][0].update(status='Complete'),
                   lambda:self.policy.update(settings_version='synthetic-settings-2'),
                   lambda:self.policy['capacities'].update(near=5)]
        self.task['state']['notes']=[]
        for mutation in mutations:
            token=self.snapshot()['snapshot_version'];mutation()
            before=self.state.export()
            with self.subTest(mutation=mutation),self.assertRaisesRegex(ValueError,'changed'):
                self.mutate(dict(kind='edit',entry_id=self.near_id,text='Next location'),expected_snapshot_version=token)
            self.assertEqual(self.state.export(),before)

    def test_reloaded_same_content_rotates_epoch_and_stale_replay_rejects(self):
        old=self.snapshot()['snapshot_version'];saved=self.state.export()
        self.state=bundle.HorizonExtensionState(saved)
        self.assertEqual(self.state.export(),saved)
        with self.assertRaisesRegex(ValueError,'changed'):
            self.mutate(dict(kind='clear',horizon='near'),expected_snapshot_version=old)
        old=self.snapshot()['snapshot_version']
        self.mutate(dict(kind='append',horizon='near',text='one'))
        with self.assertRaisesRegex(ValueError,'changed'):
            self.mutate(dict(kind='append',horizon='near',text='one'),expected_snapshot_version=old)
        self.assertEqual(len(self.state.export()['rows']['near']),2)

    def test_aba_text_changes_do_not_revive_old_snapshot(self):
        token=self.snapshot()['snapshot_version']
        self.mutate(dict(kind='edit',entry_id=self.near_id,text='temporary'))
        self.mutate(dict(kind='edit',entry_id=self.near_id,text='Next location'))
        with self.assertRaises(ValueError):
            self.mutate(dict(kind='delete',entry_id=self.near_id),expected_snapshot_version=token)

    def test_missing_targets_cannot_be_created_or_linked_but_retained_links_are_visible(self):
        for op in [dict(kind='append',horizon='near',text='x',goal_uid='a'*32),
                   dict(kind='link',entry_id=self.near_id,goal_uid='a'*32)]:
            with self.subTest(op=op),self.assertRaisesRegex(ValueError,'absent'):self.mutate(op)
        self.task['state']['goals_list']=[]
        view=service.inspect_horizon_extension(self.task,self.state,self.policy)
        self.assertEqual(next(r for r in view['entries'] if r['entry_id']==self.near_id)['link_state'],'missing')
        self.mutate(dict(kind='edit',entry_id=self.near_id,text='Retain missing link for review'))
        self.assertEqual(self.state.export()['rows']['near'][0]['goal_uid'],self.goal.uid)
        self.mutate(dict(kind='link',entry_id=self.near_id,goal_uid=None))

    def test_invalid_operations_and_policy_publish_nothing(self):
        before=self.state.export()
        invalid=[{},dict(kind=[]),dict(kind='replace'),dict(kind='clear',horizon='short'),
                 dict(kind='clear',horizon='near',extra=True),dict(kind='append',horizon='near',text=' '),
                 dict(kind='edit',entry_id=self.near_id),dict(kind='link',entry_id=self.near_id,goal_uid=3),
                 dict(kind='delete',entry_id='missing'),dict(kind='delete',entry_id='b'*32)]
        for op in invalid:
            with self.subTest(op=op),self.assertRaises(ValueError):self.mutate(op)
            self.assertEqual(before,self.state.export())
        for bad in [dict(self.policy,enabled=1),dict(self.policy,recording='guess'),
                    dict(self.policy,settings_version=''),dict(self.policy,capacities={'near':1}),
                    dict(self.policy,capacities={'near':True,'extra_long':2}),dict(self.policy,extra=1)]:
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                service.horizon_extension_snapshot(self.task,self.state,bad)
        self.assertEqual(before,self.state.export())

    def test_ids_cannot_collide_with_base_or_extension_and_allocation_is_bounded(self):
        before=self.state.export()
        for uid in [self.near_id,self.ledger.rows[HORIZON_FIELDS['long']][0]['entry_id']]:
            with patch.object(service.uuid,'uuid4',return_value=type('U',(),{'hex':uid})()) as allocate:
                with self.assertRaisesRegex(ValueError,'unique'):
                    self.mutate(dict(kind='append',horizon='near',text='new'))
                self.assertEqual(allocate.call_count,16)
            self.assertEqual(self.state.export(),before)

    def test_cancellation_at_both_checkpoints_never_publishes(self):
        before=self.snapshot()
        for cutoff in [1,2]:
            calls=[]
            def cancel():
                calls.append(1)
                if len(calls)==cutoff:raise RuntimeError('fixture cancel')
            with self.subTest(cutoff=cutoff),self.assertRaisesRegex(RuntimeError,'fixture cancel'):
                self.mutate(dict(kind='clear',horizon='near'),check_cancel=cancel)
            self.assertEqual(self.snapshot(),before)

    def test_reentrant_source_or_policy_change_at_last_check_is_not_overwritten(self):
        for change in ['source','policy','extension']:
            calls=[];before=self.state.export()
            def intervene():
                calls.append(1)
                if len(calls)==2:
                    if change=='source':self.task['state']['notes']=['new constraint']
                    elif change=='policy':self.policy['capacities']['near']-=1
                    else:self.state.revision+=1
            with self.subTest(change=change),self.assertRaisesRegex(ValueError,'changed'):
                self.mutate(dict(kind='clear',horizon='near'),check_cancel=intervene)
            self.assertEqual(self.state.export(),before)

    def test_commit_failure_restores_original_value_identity_and_revision(self):
        before=self.state._value;revision=self.state.revision
        def fail(state,value,version):
            state._value=value
            raise OSError('fixture publication')
        with patch.object(service,'_write_extension_state',side_effect=fail):
            with self.assertRaisesRegex(OSError,'fixture publication'):
                self.mutate(dict(kind='clear',horizon='near'))
        self.assertIs(self.state._value,before);self.assertEqual(self.state.revision,revision)
        self.assert_base_preserved()

    def test_restoration_failure_is_explicitly_uncertain(self):
        setter=bundle.HorizonExtensionState.__setattr__; failed=[]
        def guarded(state,key,value):
            if key=='_value' and failed:raise OSError('restore denied')
            setter(state,key,value)
        def fail(state,value,revision):
            state._value=value;failed.append(True)
            raise OSError('commit interruption')
        with patch.object(bundle.HorizonExtensionState,'__setattr__',guarded), \
             patch.object(service,'_write_extension_state',side_effect=fail):
            with self.assertRaises(service.HorizonPublicationUncertain):
                self.mutate(dict(kind='clear',horizon='near'))
        self.assert_base_preserved()

    def test_late_cancellation_is_not_checked_after_known_commit(self):
        writer=service._write_extension_state;cancelled=[]
        def publish(*args):writer(*args);cancelled.append(True)
        def cancel():
            if cancelled:raise RuntimeError('late cancellation')
        with patch.object(service,'_write_extension_state',side_effect=publish):
            result=self.mutate(dict(kind='clear',horizon='near'),check_cancel=cancel)
        self.assertTrue(result['changed']);self.assertEqual(self.state.export()['rows']['near'],[])

    def test_result_snapshot_and_saved_inputs_are_detached(self):
        saved=self.state.export();other=bundle.HorizonExtensionState(saved)
        saved['rows']['near'].clear();self.assertTrue(other.export()['rows']['near'])
        result=self.mutate(dict(kind='clear',horizon='near'))
        result['coverage_after']['near']='not_recorded';result['policy']['enabled']=False
        self.assertEqual(self.state.export()['coverage']['near'],'recorded');self.assertTrue(self.policy['enabled'])
        snap=self.snapshot();snap['bundle']['extension']['rows']['extra_long'].clear()
        self.assertTrue(self.state.export()['rows']['extra_long'])

    def test_clear_receipt_is_bounded_with_exact_omission_counts(self):
        rows=[bundle.new_extension_entry(str(i)) for i in range(75)]
        self.state=bundle.HorizonExtensionState(bundle.create_extension(near=rows))
        result=self.mutate(dict(kind='clear',horizon='near'))
        self.assertEqual((result['removed_count'],len(result['removed_entry_ids']),result['omitted_removed_ids']),(75,50,25))
        self.assertFalse(result['execution']);self.assertEqual(result['persistence'],'not_saved')
        self.assertEqual(result['after_counts']['near'],0)

    def test_actual_bundle_save_reload_retains_mutated_rows_but_invalidates_tokens(self):
        self.mutate(dict(kind='edit',entry_id=self.near_id,text='Saved correction'))
        before=self.snapshot();rich=before['bundle']
        with tempfile.TemporaryDirectory(prefix='aurora-extension-309-') as tmp:
            path=Path(tmp)/'rich.json';bundle.write_bundle(path,rich)
            restored,_=bundle.read_bundle(path)
        self.state=bundle.HorizonExtensionState(restored['extension'])
        self.assertEqual(self.snapshot()['bundle'],rich)
        self.assertNotEqual(self.snapshot()['snapshot_version'],before['snapshot_version'])
        self.assertNotIn('epoch',restored['extension'])
        self.assert_base_preserved()

    def test_two_locked_callers_use_one_snapshot_with_one_winner(self):
        expected=self.snapshot()['snapshot_version'];barrier=threading.Barrier(2);done=[];failed=[]
        def run():
            try:
                barrier.wait(5)
                done.append(self.mutate(dict(kind='append',horizon='near',text='one'),expected_snapshot_version=expected))
            except Exception as error:failed.append(error)
        threads=[threading.Thread(target=run) for _ in range(2)]
        for thread in threads:thread.start()
        for thread in threads:thread.join(10)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual((len(done),len(failed)),(1,1));self.assertIsInstance(failed[0],ValueError)
        self.assertEqual(len(self.state.export()['rows']['near']),2)


if __name__=='__main__':unittest.main()
