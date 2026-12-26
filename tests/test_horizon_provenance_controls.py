"""Shared recording control and real exact-entry handler, with no native runtime."""
import ast
import copy
from pathlib import Path
import threading
from types import SimpleNamespace
import unittest

from aurora_horizon_identity import HORIZON_FIELDS, HorizonIdentityLedger, parse_identity_arguments
from aurora_horizon_provenance import make_write_evidence
from aurora_runtime_work import WorkCancelled
from aurora_settings_registry import coerce_setting_value, resolve_setting_definition
from aurora_goal_store import MEMORY_RESULT_SCHEMA
from aurora_command_contracts import validate_command_arguments
import aurora_default_profiles as profiles

TREE = ast.parse((Path(__file__).resolve().parents[1]/'aurora2.py').read_text(encoding='utf-8'))
FUNCTIONS = {n.name: n for n in TREE.body if isinstance(n, ast.FunctionDef)}


class HorizonProvenanceControlsTests(unittest.TestCase):
    def setUp(self):
        self.stores = {field: [] for field in HORIZON_FIELDS.values()}
        self.stores[HORIZON_FIELDS['immediate']] = ['Original', 'Neighbor']
        self.ledger = HorizonIdentityLedger(self.stores)
        self.token = SimpleNamespace(check=lambda: None)
        self.s = dict(HORIZON_APPEND='legacy', HORIZON_PROVENANCE='off', HORIZON_FIELDS=HORIZON_FIELDS, GOAL_LOCK=threading.RLock(),
            SETTINGS_TRANSACTION_LOCK=threading.RLock(), coerce_setting_value=coerce_setting_value,
            require_runtime_setting_unlocked=lambda *a: None, display_message=lambda *a: None,
            MEMORY_RESULT_SCHEMA=MEMORY_RESULT_SCHEMA, current_history_actor=lambda: 'model:fixture',
            parse_identity_arguments=parse_identity_arguments, COMMAND_WORK=SimpleNamespace(current=lambda: self.token),
            WorkCancelled=WorkCancelled, horizon_goal_rows=lambda: [], horizon_identity_state=lambda **k: self.ledger,
            agent_state=SimpleNamespace(**self.stores), update_pinned_information=lambda: None,
            make_write_evidence=make_write_evidence, json=__import__('json'),
            set_runtime_value=lambda k,v: None, GOAL_SAVE_FORMAT='versioned')
        names=['set_horizon_provenance','set_horizon_provenance_command','execute_horizon_identity_command']
        exec(compile(ast.Module(body=[FUNCTIONS[n] for n in names],type_ignores=[]),'aurora2.py','exec'),self.s)

    def first(self):
        return self.ledger.inspect([])['entries'][0]

    def edit(self, row=None, text='Changed'):
        row=row or self.first()
        return self.s['execute_horizon_identity_command']('EDIT_HORIZON_ENTRY',[row['entry_id'],row['version'],text])

    def test_registry_default_scope_profile_and_strict_command(self):
        definition=resolve_setting_definition('goals.horizon_provenance')
        self.assertEqual(definition.compatibility_default,'off');self.assertTrue(definition.operator_only)
        self.assertEqual(definition.gui_tier,'advanced')
        self.assertEqual(profiles.PROFILE_FIELDS['horizon_provenance'][1],definition.key)
        for value in ['record','off']: validate_command_arguments('SET_HORIZON_PROVENANCE',[value])
        for args in [['on'],['record','lost']]:
            with self.subTest(args=args),self.assertRaises(ValueError):validate_command_arguments('SET_HORIZON_PROVENANCE',args)

    def test_policy_change_query_and_denied_change_do_not_mutate_memory(self):
        before=self.ledger.export();command=self.s['set_horizon_provenance_command']
        command(['record'],True);command([],False)
        self.assertEqual(self.s['HORIZON_PROVENANCE'],'record')
        with self.assertRaises(ValueError):command(['off'],False)
        with self.assertRaises(ValueError):command(['typo'],True)
        def locked(*args):raise ValueError('locked')
        self.s['require_runtime_setting_unlocked']=locked
        with self.assertRaises(ValueError):command(['off'],True)
        self.assertEqual(self.s['HORIZON_PROVENANCE'],'record');self.assertEqual(self.ledger.export(),before)

    def test_recorded_edit_uses_actor_and_exact_prewrite_identity_without_backfill(self):
        self.s['HORIZON_PROVENANCE']='record';before=self.first();neighbor=self.ledger.inspect([])['entries'][1]
        result=self.edit(before);after=self.first();p=after['provenance']
        self.assertTrue(result['success'],result);self.assertIsNone(p['origin'])
        self.assertEqual(p['last_content_write']['actor'],'model:fixture')
        self.assertEqual(p['last_content_write']['source_version'],before['version'])
        self.assertEqual(p['last_content_write']['source_id'],'entry:'+before['entry_id'])
        self.assertEqual(self.ledger.inspect([])['entries'][1],neighbor)
        self.assertIn('bulk_replace',result['provenance_recording']['coverage'])
        self.assertIn('hierarchy_sync',result['provenance_recording']['coverage'])
        self.assertIn('append',result['provenance_recording']['uncovered'])

    def test_default_off_and_noop_do_not_invent_attribution(self):
        self.assertTrue(self.edit()['success']);self.assertNotIn('provenance',self.first())
        self.s['HORIZON_PROVENANCE']='record';before=self.ledger.export()
        self.assertFalse(self.edit(text='Changed')['changed']);self.assertEqual(self.ledger.export(),before)

    def test_off_after_record_clears_only_invalid_current_writer_claims(self):
        self.s['HORIZON_PROVENANCE']='record';self.edit();before=self.first()
        self.s['HORIZON_PROVENANCE']='off';self.assertTrue(self.edit(text='Unrecorded')['success'])
        after=self.first()['provenance'];self.assertEqual(after['origin'],before['provenance']['origin'])
        self.assertIsNone(after['last_content_write']);self.assertIsNone(after['last_mutation'])

    def test_evidence_failure_cancellation_and_stale_token_do_not_partially_edit(self):
        self.s['HORIZON_PROVENANCE']='record';before=self.ledger.export();stores=copy.deepcopy(self.stores)
        def fail(*a,**k):raise ValueError('bad evidence')
        self.s['make_write_evidence']=fail;self.assertFalse(self.edit()['success'])
        self.assertEqual(self.ledger.export(),before);self.assertEqual(self.stores,stores)
        self.s['make_write_evidence']=make_write_evidence
        def cancel():raise WorkCancelled('cancelled')
        self.token.check=cancel;self.assertTrue(self.edit()['cancelled'])
        self.assertEqual(self.ledger.export(),before)
        self.token.check=lambda:None;row=self.first();self.edit();after=self.ledger.export()
        self.assertFalse(self.edit(row,text='stale')['success']);self.assertEqual(self.ledger.export(),after)

    def test_link_evidence_does_not_relabel_content_writer(self):
        self.s['HORIZON_PROVENANCE']='record';self.edit();before=self.first()
        goal={'uid':'a'*32};self.s['horizon_goal_rows']=lambda:[goal]
        result=self.s['execute_horizon_identity_command']('LINK_HORIZON_GOAL',[before['entry_id'],before['version'],goal['uid']])
        self.assertTrue(result['success'],result)
        after=self.first()['provenance'];self.assertEqual(after['last_mutation']['operation'],'link')
        self.assertEqual(after['last_content_write'],before['provenance']['last_content_write'])


if __name__=='__main__':unittest.main()
