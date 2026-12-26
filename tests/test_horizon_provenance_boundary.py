"""Current legacy/preserve behavior before adding any per-entry origin policy."""
import copy
import unittest

import test_aurora_horizon_controls as controls
from aurora_horizon_identity import HORIZON_FIELDS


class HorizonProvenanceBoundaryTests(unittest.TestCase):
    def setUp(self):
        # Reuse guarded extraction of the real runtime functions, not an imitation.
        fixture=controls.HorizonControlsTests();fixture.setUp();self.s=fixture.scope
        self.state=self.s['agent_state'];self.s['HIERARCHY_DISPATCH']='advisory'

    def rows(self):
        return self.s['horizon_identity_state'](create=True).inspect([])['entries']

    def stores(self):
        return {field:getattr(self.state,field) for field in HORIZON_FIELDS.values()}

    def seed_hierarchy(self,text):
        self.s['hierarchical_tasks'][:]=[[{'description':text+str(n)}] for n in range(4)]

    def test_preserve_freezes_derived_entries_too_not_just_manual(self):
        self.seed_hierarchy('Derived old ');self.s['sync_action_horizons_from_hierarchical_tasks']()
        before=self.rows();self.s['set_horizon_sync']('preserve');self.seed_hierarchy('Derived new ')
        self.s['sync_action_horizons_from_hierarchical_tasks']()
        self.assertEqual(self.rows(),before)

    def test_legacy_refresh_overwrites_an_exact_manual_correction(self):
        self.seed_hierarchy('Derived ');self.s['sync_action_horizons_from_hierarchical_tasks']()
        before=self.rows();row=before[0];ledger=self.s['horizon_identity_state']()
        ledger.edit(self.stores(),row['entry_id'],row['version'],'Manual correction')
        self.s['sync_action_horizons_from_hierarchical_tasks']()
        after=self.rows()
        self.assertEqual(after[0]['text'],'Derived 0')
        self.assertNotEqual(after[0]['entry_id'],row['entry_id'])
        self.assertEqual(after[1:],before[1:])

    def test_preserve_keeps_manual_correction_link_and_neighbors(self):
        self.seed_hierarchy('Derived ');self.s['sync_action_horizons_from_hierarchical_tasks']()
        row=self.rows()[0];ledger=self.s['horizon_identity_state']()
        goal=dict(uid='a'*32,id=1,status='Incomplete')
        ledger.link(row['entry_id'],row['version'],goal['uid'],[goal])
        row=self.rows()[0];ledger.edit(self.stores(),row['entry_id'],row['version'],'Manual correction')
        before=self.rows();self.s['set_horizon_sync']('preserve');self.seed_hierarchy('Next ')
        self.s['sync_action_horizons_from_hierarchical_tasks']()
        self.assertEqual(self.rows(),before)
        self.assertEqual(self.rows()[0]['goal_uid'],goal['uid'])

    def test_same_text_cannot_establish_a_new_origin(self):
        self.seed_hierarchy('manual ')
        for n,field in enumerate(HORIZON_FIELDS.values()):getattr(self.state,field)[:]=['manual '+str(n)]
        before=self.rows();saved=self.s['horizon_identity_state']().export()
        self.s['sync_action_horizons_from_hierarchical_tasks']()
        self.assertEqual(self.rows(),before)
        self.assertEqual(self.s['horizon_identity_state']().export(),saved)

    def test_policy_toggles_alone_do_not_relabel_or_delete(self):
        before=self.rows();stores=copy.deepcopy(self.stores())
        for policy in ['preserve','legacy','preserve']:
            self.s['set_horizon_sync'](policy)
            self.assertEqual(self.rows(),before);self.assertEqual(self.stores(),stores)

    def test_missing_hierarchy_level_clears_only_in_legacy_mode(self):
        before=self.rows();self.s['set_horizon_sync']('preserve')
        self.s['hierarchical_tasks'][:]=[];self.s['sync_action_horizons_from_hierarchical_tasks']()
        self.assertEqual(self.rows(),before)
        self.s['set_horizon_sync']('legacy');self.s['sync_action_horizons_from_hierarchical_tasks']()
        self.assertEqual(self.rows(),[])


if __name__=='__main__':unittest.main()
