"""Frozen hierarchy source and derived memory publish together; no native runtime."""
import ast
import copy
import hashlib
import json
from pathlib import Path
import re
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aurora_horizon_identity import HORIZON_FIELDS, HorizonIdentityLedger
from aurora_horizon_provenance import make_write_evidence
from aurora_runtime_work import CancellationDomain, WorkCancelled

TREE=ast.parse((Path(__file__).resolve().parents[1]/'aurora2.py').read_text(encoding='utf-8'))
FUNCTIONS={n.name:n for n in TREE.body if isinstance(n,ast.FunctionDef)}


class HierarchyPublicationTests(unittest.TestCase):
    def setUp(self):
        self.stores={field:[field+' old'] for field in HORIZON_FIELDS.values()}
        self.hierarchy=[[{'description':'Original'}]]
        self.state=SimpleNamespace(**self.stores,hierarchical_tasks=self.hierarchy)
        self.work=CancellationDomain()
        self.s=dict(agent_state=self.state,hierarchical_tasks=self.hierarchy,GOAL_LOCK=threading.RLock(),
            SETTINGS_TRANSACTION_LOCK=threading.RLock(),HORIZON_SYNC='legacy',HORIZON_PROVENANCE='record',
            COMMAND_WORK=self.work,HorizonIdentityLedger=HorizonIdentityLedger,HORIZON_FIELDS=HORIZON_FIELDS,
            copy=copy,json=json,hashlib=hashlib,re=re,make_write_evidence=make_write_evidence,
            current_history_actor=lambda:'model:fixture',is_known_command=lambda text:text.startswith('GB:'),
            MAX_ROUTE_ITEMS=2,MAX_MID_TERM_ITEMS=2,MAX_LONG_TERM_ITEMS=3)
        names=['build_hierarchical_tasks','parse_hierarchical_tasks','build_horizon_projection','sync_action_horizons_from_hierarchical_tasks',
            'summarize_hierarchical_action','normalize_memory_item','normalize_text_content','dedupe_preserve_order',
            'construct_hierarchical_tasks_text','horizon_identity_state']
        exec(compile(ast.Module(body=[FUNCTIONS[n] for n in names],type_ignores=[]),'aurora2.py','exec'),self.s)

    def text(self,prefix='New'):
        return '\n'.join(f'**Level {n}**\n- **Action 1**: {prefix} {n}' for n in range(1,6))

    def publish(self,text=None):
        self.s['parse_hierarchical_tasks'](self.text() if text is None else text,sync_horizons=True)

    def snapshot(self):
        ledger=getattr(self.state,'horizon_identity',None)
        return copy.deepcopy(self.hierarchy),copy.deepcopy(self.stores),ledger.export() if ledger else None

    def test_parser_roundtrip_preserves_existing_fields_commands_and_placeholders(self):
        text='''**Level 1**
- **Move 1**: `GB:press(a)`
  - **Priority**: High
  - **Significance**: Critical
  - **Associated Goal**: town
  - **Why**: follow route
  - **Thought**: inspect next
  - **Notes**: keep detail
**Level 2**
- **Plan 1**: look for map'''
        self.s['parse_hierarchical_tasks'](text)
        first=copy.deepcopy(self.hierarchy)
        self.s['parse_hierarchical_tasks'](self.s['construct_hierarchical_tasks_text']())
        self.assertEqual(self.hierarchy,first)
        self.assertEqual(first[0][0]['command'],'GB:press(a)')
        self.assertEqual(first[0][0]['notes'],'keep detail')
        self.assertEqual(first[1][0]['description'],'look for map')

    def test_direct_parse_retains_old_no_sync_behavior_and_list_alias(self):
        old=copy.deepcopy(self.stores);alias=self.hierarchy
        self.s['parse_hierarchical_tasks'](self.text())
        self.assertEqual(self.stores,old);self.assertIs(alias,self.state.hierarchical_tasks)
        self.assertFalse(hasattr(self.state,'horizon_identity'))

    def test_parser_failure_preserves_complete_previous_source_and_horizons(self):
        before=self.snapshot()
        self.s['is_known_command']=lambda text:(_ for _ in ()).throw(ValueError('fixture parser failure'))
        with self.assertRaises(ValueError):self.publish()
        self.assertEqual(self.snapshot(),before)

    def test_frozen_source_digest_matches_all_derived_lists(self):
        aliases=dict(self.stores);self.publish()
        digest='sha256:'+hashlib.sha256(json.dumps(self.hierarchy,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
        for row in self.state.horizon_identity.inspect([])['entries']:
            event=row['provenance']['origin']
            self.assertEqual(event['kind'],'hierarchy');self.assertEqual(event['actor'],'model:fixture')
            self.assertEqual(event['source_id'],'hierarchical_tasks');self.assertEqual(event['source_version'],digest)
        self.assertTrue(all(aliases[k] is self.stores[k] for k in aliases))
        self.assertEqual(self.stores[HORIZON_FIELDS['long']],['New 4','New 5'])

    def test_same_text_metadata_change_retains_original_materialization_evidence(self):
        self.publish();before=self.state.horizon_identity.export()
        self.publish(self.text()+'\n- **Notes**: new source detail')
        self.assertEqual(self.state.horizon_identity.export(),before)
        self.assertEqual(self.hierarchy[-1][0]['notes'],'new source detail')

    def test_mixed_unchanged_unknown_and_new_derived_rows_do_not_backfill(self):
        field=HORIZON_FIELDS['immediate'];self.stores[field][:]=['New 1']
        self.state.horizon_identity=HorizonIdentityLedger(self.stores)
        old=copy.deepcopy(self.state.horizon_identity.rows[field])
        self.publish()
        self.assertEqual(self.state.horizon_identity.rows[field],old)
        self.assertNotIn('provenance',old[0])
        self.assertEqual(self.state.horizon_identity.rows[HORIZON_FIELDS['short']][0]['provenance']['origin']['kind'],'hierarchy')

    def test_preserve_updates_source_but_freezes_all_horizon_metadata(self):
        self.publish();before=self.snapshot();self.s['HORIZON_SYNC']='preserve'
        self.publish(self.text('Later'))
        self.assertNotEqual(self.hierarchy,before[0]);self.assertEqual(self.snapshot()[1:],before[1:])

    def test_off_keeps_lazy_identity_and_legacy_empty_level_clear(self):
        self.s['HORIZON_PROVENANCE']='off';self.publish()
        self.assertFalse(hasattr(self.state,'horizon_identity'))
        self.publish('')
        self.assertEqual(self.hierarchy,[]);self.assertTrue(all(not v for v in self.stores.values()))

    def test_bad_evidence_leaves_source_and_all_four_lists_unchanged(self):
        self.publish();before=self.snapshot()
        self.s['make_write_evidence']=lambda *a,**k:dict(make_write_evidence(*a,**k),actor=3)
        with self.assertRaises(ValueError):self.publish(self.text('Bad'))
        self.assertEqual(self.snapshot(),before)

    def test_cancel_during_evidence_preparation_leaves_both_source_and_projection(self):
        before=self.snapshot()
        def cancel(*a,**k):
            event=make_write_evidence(*a,**k);self.work.cancel('fixture');return event
        self.s['make_write_evidence']=cancel
        with self.assertRaises(WorkCancelled):self.publish()
        self.assertEqual(self.snapshot(),before)

    def test_identity_allocation_failure_leaves_source_and_projection(self):
        self.publish();before=self.snapshot()
        with patch('aurora_horizon_identity.uuid.uuid4',side_effect=RuntimeError('fixture allocation')):
            with self.assertRaises(RuntimeError):self.publish(self.text('Later'))
        self.assertEqual(self.snapshot(),before)

    def test_dedupe_caps_and_associated_goal_are_unchanged(self):
        self.hierarchy[:]=[[{'description':v,'associated_goal':'town'} for v in ['A','a','B','C']]]
        self.s['sync_action_horizons_from_hierarchical_tasks']()
        self.assertEqual(self.stores[HORIZON_FIELDS['immediate']],['A | goal=town','B | goal=town'])
        self.assertTrue(all(not self.stores[f] for f in list(HORIZON_FIELDS.values())[1:]))

    def test_non_serializable_source_fails_only_recording_path_before_publication(self):
        self.hierarchy[0][0]['unknown_extension']=object();before=self.snapshot()[1:]
        with self.assertRaises(TypeError):self.s['sync_action_horizons_from_hierarchical_tasks']()
        self.assertEqual(self.snapshot()[1:],before)
        self.s['HORIZON_PROVENANCE']='off';self.s['sync_action_horizons_from_hierarchical_tasks']()
        self.assertEqual(self.stores[HORIZON_FIELDS['immediate']],['Original'])

    def test_cooperating_source_writer_cannot_interleave_snapshot_and_projection(self):
        entered=threading.Event();release=threading.Event();attempted=threading.Event();errors=[]
        first_snapshot=[]
        def evidence(*a,**k):
            if not entered.is_set():
                entered.set()
                if not release.wait(3):raise AssertionError('fixture timeout')
            return make_write_evidence(*a,**k)
        self.s['make_write_evidence']=evidence
        def write(text,signal=False):
            if signal:attempted.set()
            try:
                with self.s['SETTINGS_TRANSACTION_LOCK'],self.s['GOAL_LOCK']:
                    self.publish(text)
                    if not signal:first_snapshot.append(self.snapshot())
            except BaseException as exc:errors.append(repr(exc))
        first=threading.Thread(target=write,args=(self.text('First'),));second=threading.Thread(target=write,args=(self.text('Second'),True))
        first.start()
        try:
            self.assertTrue(entered.wait(3));second.start();self.assertTrue(attempted.wait(3))
            self.assertEqual(self.hierarchy[0][0]['description'],'Original')
        finally:
            release.set();first.join(3)
            if second.ident is not None:second.join(3)
        self.assertFalse(first.is_alive() or second.is_alive());self.assertFalse(errors,errors)
        self.assertEqual(first_snapshot[0][0][0][0]['description'],'First 1')
        self.assertEqual(first_snapshot[0][1][HORIZON_FIELDS['immediate']],['First 1'])
        self.assertEqual(self.hierarchy[0][0]['description'],'Second 1')
        self.assertEqual(self.stores[HORIZON_FIELDS['immediate']],['Second 1'])


if __name__=='__main__':unittest.main()
