"""Atomic compatibility-list/identity publication and actual runtime writer boundaries."""
import ast
from contextlib import nullcontext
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
from aurora_runtime_work import WorkCancelled

TREE = ast.parse((Path(__file__).resolve().parents[1] / 'aurora2.py').read_text(encoding='utf-8'))
FUNCTIONS = {n.name: n for n in TREE.body if isinstance(n, ast.FunctionDef)}
IMMEDIATE = HORIZON_FIELDS['immediate']
SHORT = HORIZON_FIELDS['short']


class BulkPublicationTests(unittest.TestCase):
    def setUp(self):
        self.stores = {field: [field + ' old'] for field in HORIZON_FIELDS.values()}
        self.ledger = HorizonIdentityLedger(self.stores)
        self.event = make_write_evidence('explicit', 'replace', actor='operator:fixture')

    def test_multiple_stores_keep_list_objects_and_invalidate_only_changed_rows(self):
        before = self.ledger.inspect([])['entries']; aliases = dict(self.stores)
        self.ledger.replace_stores(self.stores, {IMMEDIATE:['new'],SHORT:['new short']}, evidence_by_field={IMMEDIATE:self.event})
        after = self.ledger.inspect([])['entries']
        self.assertEqual(after[2:], before[2:])
        self.assertTrue(all(aliases[k] is self.stores[k] for k in aliases))
        self.assertNotEqual(after[0]['entry_id'], before[0]['entry_id'])
        self.assertEqual(after[0]['provenance']['origin'], self.event)
        self.assertNotIn('provenance', after[1])

    def test_invalid_second_evidence_does_not_publish_first_store_or_metadata(self):
        before = self.ledger.export(); stores = copy.deepcopy(self.stores)
        with self.assertRaises(ValueError):
            self.ledger.replace_stores(self.stores,{IMMEDIATE:['new'],SHORT:['other']},
                evidence_by_field={IMMEDIATE:self.event,SHORT:dict(self.event,actor=7)})
        self.assertEqual(self.stores,stores);self.assertEqual(self.ledger.export(),before)

    def test_cancel_after_preparation_leaves_all_state_unchanged(self):
        before=self.ledger.export();stores=copy.deepcopy(self.stores);calls=[]
        def cancel():
            calls.append(1)
            if len(calls)==2:raise WorkCancelled('fixture')
        with self.assertRaises(WorkCancelled):
            self.ledger.replace_stores(self.stores,{IMMEDIATE:['new']},evidence_by_field={IMMEDIATE:self.event},check_cancel=cancel)
        self.assertEqual(self.stores,stores);self.assertEqual(self.ledger.export(),before)

    def test_id_preparation_failure_does_not_partially_publish(self):
        before=self.ledger.export();stores=copy.deepcopy(self.stores)
        with patch('aurora_horizon_identity.uuid.uuid4',side_effect=RuntimeError('fixture allocation failure')):
            with self.assertRaises(RuntimeError):self.ledger.replace_stores(self.stores,{IMMEDIATE:['new']})
        self.assertEqual(self.stores,stores);self.assertEqual(self.ledger.export(),before)

    def test_noop_and_empty_replacement_do_not_create_origins_for_old_text(self):
        before=self.ledger.export()
        self.ledger.replace_stores(self.stores,{IMMEDIATE:list(self.stores[IMMEDIATE])},evidence_by_field={IMMEDIATE:self.event})
        self.assertEqual(self.ledger.export(),before)
        self.ledger.replace_stores(self.stores,{IMMEDIATE:[]},evidence_by_field={IMMEDIATE:self.event})
        self.assertEqual(self.ledger.rows[IMMEDIATE],[]);self.assertEqual(self.stores[IMMEDIATE],[])

    def test_unobserved_write_then_restore_does_not_resurrect_old_identity(self):
        old=self.ledger.inspect([])['entries'][0];original=list(self.stores[IMMEDIATE])
        self.stores[IMMEDIATE][:]=['unknown direct mutation']
        self.ledger.replace_stores(self.stores,{IMMEDIATE:original})
        row=self.ledger.inspect([])['entries'][0]
        self.assertNotEqual(row['entry_id'],old['entry_id']);self.assertNotIn('provenance',row)
        with self.assertRaises(ValueError):self.ledger.edit(self.stores,old['entry_id'],old['version'],'stale')

    def test_bad_field_or_target_type_rejects_before_any_changes(self):
        before=self.ledger.export();stores=copy.deepcopy(self.stores)
        for changes,evidence in [({'typo':['x']},None),({IMMEDIATE:['x']},{SHORT:self.event}),({IMMEDIATE:[7]},None)]:
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                self.ledger.replace_stores(self.stores,changes,evidence_by_field=evidence)
        self.assertEqual(self.stores,stores);self.assertEqual(self.ledger.export(),before)


class RuntimeBulkWriterTests(unittest.TestCase):
    def setUp(self):
        self.stores={field:[field+' old'] for field in HORIZON_FIELDS.values()}
        self.state=SimpleNamespace(**self.stores,notes=['old note'])
        self.token=SimpleNamespace(check=lambda:None)
        self.refresh=[]
        self.s=dict(agent_state=self.state,HORIZON_FIELDS=HORIZON_FIELDS,HorizonIdentityLedger=HorizonIdentityLedger,
            GOAL_LOCK=threading.RLock(),SETTINGS_TRANSACTION_LOCK=threading.RLock(),nullcontext=nullcontext,HORIZON_APPEND='legacy',HORIZON_PROVENANCE='record',hashlib=hashlib,json=json,re=re,
            make_write_evidence=make_write_evidence,current_history_actor=lambda:'model:fixture',
            COMMAND_WORK=SimpleNamespace(current=lambda:self.token),update_pinned_information=lambda:self.refresh.append(1))
        names=['horizon_identity_state','normalize_text_content','normalize_memory_item','dedupe_preserve_order','parse_memory_items',
               'publish_memory_store','replace_memory_store','publish_memory_append','append_memory_store']
        exec(compile(ast.Module(body=[FUNCTIONS[n] for n in names],type_ignores=[]),'aurora2.py','exec'),self.s)

    def test_recorded_replace_normalizes_caps_and_records_prewrite_target(self):
        original=list(self.stores[IMMEDIATE])
        result=self.s['replace_memory_store'](self.stores[IMMEDIATE],'  First ; first ; Second ; Third',limit=2)
        self.assertEqual(result,['First','Second']);self.assertEqual(len(self.refresh),1)
        rows=self.state.horizon_identity.inspect([])['entries'];p=rows[0]['provenance']['origin']
        self.assertEqual(p['actor'],'model:fixture');self.assertEqual(p['source_id'],'horizon_store:'+IMMEDIATE)
        self.assertEqual(p['source_version'],'sha256:'+hashlib.sha256(json.dumps(original,ensure_ascii=False,separators=(',',':')).encode()).hexdigest())
        self.assertNotIn('provenance',rows[2])

    def test_default_off_keeps_lazy_metadata_and_legacy_invalidation(self):
        self.s['HORIZON_PROVENANCE']='off'
        self.s['replace_memory_store'](self.stores[IMMEDIATE],['plain'])
        self.assertFalse(hasattr(self.state,'horizon_identity'))
        ledger=self.s['horizon_identity_state'](create=True);old=ledger.inspect([])['entries'][0]
        self.s['replace_memory_store'](self.stores[IMMEDIATE],['changed'])
        row=ledger.inspect([])['entries'][0]
        self.assertNotIn('provenance',row);self.assertNotEqual(row['entry_id'],old['entry_id'])

    def test_noop_does_not_create_ledger_or_refresh_evidence(self):
        self.s['replace_memory_store'](self.stores[IMMEDIATE],list(self.stores[IMMEDIATE]))
        self.assertFalse(hasattr(self.state,'horizon_identity'))
        self.s['replace_memory_store'](self.stores[IMMEDIATE],['changed']);before=self.state.horizon_identity.export()
        self.s['replace_memory_store'](self.stores[IMMEDIATE],['changed'])
        self.assertEqual(self.state.horizon_identity.export(),before)

    def test_evidence_failure_and_cancel_do_not_attach_ledger_or_change_text(self):
        original=copy.deepcopy(self.stores)
        def fail(*a,**k):raise ValueError('bad evidence')
        self.s['make_write_evidence']=fail
        with self.assertRaises(ValueError):self.s['replace_memory_store'](self.stores[IMMEDIATE],['new'])
        self.assertFalse(hasattr(self.state,'horizon_identity'));self.assertEqual(self.stores,original)
        self.s['make_write_evidence']=make_write_evidence
        self.token.check=lambda:(_ for _ in ()).throw(WorkCancelled('fixture'))
        with self.assertRaises(WorkCancelled):self.s['replace_memory_store'](self.stores[IMMEDIATE],['new'])
        self.assertEqual(self.stores,original);self.assertFalse(self.refresh)

    def test_append_dedupe_caps_clear_attribution_without_relabeling_retained_text(self):
        self.s['replace_memory_store'](self.stores[IMMEDIATE],['old','keep'])
        before=self.state.horizon_identity.export()
        self.s['append_memory_store'](self.stores[IMMEDIATE],['KEEP'],limit=2)
        self.assertEqual(self.state.horizon_identity.export(),before)
        result=self.s['append_memory_store'](self.stores[IMMEDIATE],['new'],limit=2)
        self.assertEqual(result,['keep','new'])
        self.assertTrue(all('provenance' not in row for row in self.state.horizon_identity.rows[IMMEDIATE]))
        self.assertFalse({r['entry_id'] for r in before['rows'][IMMEDIATE]} & {r['entry_id'] for r in self.state.horizon_identity.rows[IMMEDIATE]})

    def test_non_horizon_notes_never_receive_horizon_evidence(self):
        self.s['make_write_evidence']=lambda *a,**k:(_ for _ in ()).throw(AssertionError('unexpected'))
        self.s['replace_memory_store'](self.state.notes,'new note')
        self.assertEqual(self.state.notes,['new note']);self.assertFalse(hasattr(self.state,'horizon_identity'))

    def test_competing_writer_observes_complete_prior_publication(self):
        entered=threading.Event();release=threading.Event();attempted=threading.Event();errors=[];calls=[]
        def evidence(*args,**kwargs):
            calls.append(kwargs['source_version'])
            if len(calls)==1:
                entered.set()
                if not release.wait(3):raise AssertionError('fixture timeout')
            return make_write_evidence(*args,**kwargs)
        self.s['make_write_evidence']=evidence
        def write(text,signal=False):
            if signal:attempted.set()
            try:self.s['replace_memory_store'](self.stores[IMMEDIATE],[text])
            except BaseException as exc:errors.append(repr(exc))
        first=threading.Thread(target=write,args=('first',));second=threading.Thread(target=write,args=('second',True))
        first.start()
        try:
            self.assertTrue(entered.wait(3));second.start();self.assertTrue(attempted.wait(3))
            self.assertEqual(len(calls),1);self.assertFalse(hasattr(self.state,'horizon_identity'))
        finally:
            release.set();first.join(3)
            if second.ident is not None:second.join(3)
        self.assertFalse(first.is_alive() or second.is_alive());self.assertFalse(errors,errors)
        self.assertEqual(self.stores[IMMEDIATE],['second'])
        self.assertEqual(calls[1],'sha256:'+hashlib.sha256(b'["first"]').hexdigest())
        self.assertEqual(self.state.horizon_identity.rows[IMMEDIATE][0]['text'],'second')


if __name__=='__main__':unittest.main()
