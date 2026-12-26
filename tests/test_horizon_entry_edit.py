"""Granular edits retain exact identities/links without weakening legacy boundaries."""
import copy
import tempfile
import unittest
from pathlib import Path

from aurora_horizon_identity import HorizonIdentityLedger, HORIZON_FIELDS, parse_identity_arguments
from aurora_goal_store import Goal, encode_goals, read_document, write_document
from aurora_command_contracts import validate_command_arguments, describe_command_contract, command_failure_stops_batch


class HorizonEntryEditTests(unittest.TestCase):
    def setUp(self):
        self.stores = {field: ['First', 'Second'] for field in HORIZON_FIELDS.values()}
        self.ledger = HorizonIdentityLedger(self.stores)
        self.goals = encode_goals([Goal('Objective', id=1)], include_identity=True)

    def entries(self, ledger=None):
        return (ledger or self.ledger).inspect(self.goals)['entries']

    def edit(self, row, text):
        return self.ledger.edit(self.stores, row['entry_id'], row['version'], text)

    def test_exact_edit_preserves_link_identity_neighbors_and_other_horizons(self):
        row = self.entries()[0]
        self.ledger.link(row['entry_id'], row['version'], self.goals[0]['uid'], self.goals)
        before = self.entries();row = before[0]
        result = self.edit(row, 'Check east, then west; keep this one note')
        after = self.entries()
        self.assertEqual(after[1:], before[1:])
        self.assertEqual(after[0]['entry_id'], row['entry_id'])
        self.assertEqual(after[0]['goal_uid'], row['goal_uid'])
        self.assertEqual(after[0]['revision'], row['revision']+1)
        self.assertNotEqual(after[0]['version'], row['version'])
        self.assertEqual(self.stores['pinned_immediate_actions'], ['Check east, then west; keep this one note', 'Second'])
        self.assertTrue(result['changed']);self.assertTrue(result['goal_link_preserved'])
        self.assertEqual(result['before']['text'], 'First')
        self.assertEqual(self.ledger.sync(self.stores), [])

    def test_noop_preserves_version_and_saved_rows(self):
        row = self.entries()[0];before = self.ledger.export()
        self.assertFalse(self.edit(row, row['text'])['changed'])
        self.assertEqual(self.ledger.export(), before)
        self.assertEqual(self.entries()[0], row)

    def test_old_token_cannot_overwrite_newer_edit(self):
        row = self.entries()[0];self.edit(row, 'New plan')
        before = copy.deepcopy(self.stores);metadata = self.ledger.export()
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.edit(row, 'Stale plan')
        self.assertEqual(self.stores, before);self.assertEqual(self.ledger.export(), metadata)

    def test_duplicate_text_does_not_merge_entries_or_lose_links(self):
        row = self.entries()[0];self.edit(row, 'Second')
        after = self.entries()
        self.assertEqual(after[0]['text'], after[1]['text'])
        self.assertNotEqual(after[0]['entry_id'], after[1]['entry_id'])
        self.edit(after[1], 'Only second identity changes')
        self.assertEqual(self.entries()[0], after[0])

    def test_missing_link_is_preserved_unresolved_without_rebinding(self):
        row = self.entries()[0]
        self.ledger.link(row['entry_id'], row['version'], self.goals[0]['uid'], self.goals)
        row = self.entries()[0];self.goals=[]
        self.edit(row, 'Review missing objective')
        self.assertEqual(self.entries()[0]['link_state'], 'missing')
        self.assertEqual(self.entries()[0]['goal_uid'], row['goal_uid'])

    def test_legacy_bulk_replacement_still_invalidates_affected_identities(self):
        old = self.entries();self.stores['pinned_immediate_actions'][:]=['Bulk replacement']
        self.ledger.sync(self.stores)
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.edit(old[0], 'Late edit')
        self.assertEqual(self.entries()[1:], old[2:])

    def test_unsynchronized_store_change_rejects_before_editing_anything(self):
        row = self.entries()[0];self.stores['pinned_immediate_actions'][1]='Changed externally'
        before=copy.deepcopy(self.stores);metadata=self.ledger.export()
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.edit(row, 'Do not apply')
        self.assertEqual(self.stores,before);self.assertEqual(self.ledger.export(),metadata)

    def test_versioned_roundtrip_retains_edit_link_and_ids_but_rejects_old_epoch(self):
        row=self.entries()[0];self.ledger.link(row['entry_id'],row['version'],self.goals[0]['uid'],self.goals)
        self.edit(self.entries()[0],'Edited plan');old=self.entries()[0]
        state=dict(self.stores,goals_list=self.goals,horizon_identity=self.ledger.export())
        with tempfile.TemporaryDirectory(prefix='aurora-entry-edit-') as directory:
            path=Path(directory)/'tasks.json';write_document(path,state)
            loaded,_,_=read_document(path)
        restored=HorizonIdentityLedger(loaded,loaded['horizon_identity']);fresh=self.entries(restored)[0]
        for key in ['entry_id','goal_uid','text','revision']:self.assertEqual(fresh[key],old[key])
        with self.assertRaisesRegex(ValueError,'reloaded'):
            restored.edit(loaded,old['entry_id'],old['version'],'Stale after reload')

    def test_legacy_save_omits_identity_without_losing_edited_text(self):
        self.edit(self.entries()[0],'Edited legacy text')
        state=dict(self.stores,goals_list=self.goals,horizon_identity=self.ledger.export())
        with tempfile.TemporaryDirectory(prefix='aurora-entry-edit-') as directory:
            path=Path(directory)/'tasks.json';result=write_document(path,state,format='legacy');loaded,_,_=read_document(path)
        self.assertTrue(result['identity_omitted']);self.assertNotIn('horizon_identity',loaded)
        self.assertEqual(loaded['pinned_immediate_actions'][0],'Edited legacy text')

    def test_contract_rejects_missing_empty_extra_or_invalid_values(self):
        row=self.entries()[0];args=[row['entry_id'],row['version'],'Text, punctuation; stays literal']
        validate_command_arguments('EDIT_HORIZON_ENTRY',args)
        self.assertEqual(parse_identity_arguments('EDIT_HORIZON_ENTRY',args)['text'],args[2])
        self.assertTrue(command_failure_stops_batch('EDIT_HORIZON_ENTRY'))
        self.assertEqual(describe_command_contract('EDIT_HORIZON_ENTRY')['parameters'][-1]['name'],'text')
        for bad in [args[:2],args+['ignored'],args[:2]+[''],args[:2]+['  '],args[:2]+['bad\x00'],['1']+args[1:]]:
            before=copy.deepcopy(self.stores);metadata=self.ledger.export()
            with self.assertRaises(ValueError):validate_command_arguments('EDIT_HORIZON_ENTRY',bad)
            if len(bad)==3:
                with self.assertRaises(ValueError):self.ledger.edit(self.stores,*bad)
            self.assertEqual(self.stores,before);self.assertEqual(self.ledger.export(),metadata)


if __name__=='__main__':unittest.main()
