import ast
import copy
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from aurora_navigation_context import normalize_navigation
from aurora_navigation_inclusion_panel import inclusion_change, readable_inclusion, describe_configuration


class InclusionContractTests(unittest.TestCase):
    def setUp(self):
        self.config=normalize_navigation(json.dumps(dict(mode='selected',source=dict(kind='context_workspace',location=str(Path('fixture/index.json').absolute()),version='a'*64),selection=['b'*32])))
        cfg=json.loads(self.config)
        self.preview=dict(status='preview',source=cfg['source'],selection=cfg['selection'],options=cfg['options'],cards=[{}],coverage=dict(omitted=0))

    def test_enable_matches_existing_shared_config_without_mutating_preview(self):
        before=copy.deepcopy(self.preview)
        self.assertEqual(inclusion_change(self.preview,'Use current preview','reject','{"mode":"off"}'),self.config)
        self.assertEqual(self.preview,before)

    def test_responses_policy_is_deliberate_and_available_when_clearing(self):
        for action in ('Use current preview','Off (keep selection)','Off (clear selection)'):
            value=inclusion_change(self.preview,action,'reject',self.config,responses_policy='fresh_chain_on_change')
            self.assertEqual(json.loads(value)['responses_policy'],'fresh_chain_on_change')
            self.assertIn('fresh_chain_on_change',describe_configuration(value))
        with self.assertRaises(ValueError):inclusion_change(self.preview,'Use current preview','reject',self.config,responses_policy='guess')

    def test_off_preserves_or_explicitly_clears_selection(self):
        kept=json.loads(inclusion_change(None,'Off (keep selection)','reject',self.config))
        self.assertEqual(kept,dict(json.loads(self.config),mode='off'))
        self.assertEqual(inclusion_change(None,'Off (clear selection)','reject',self.config),'{"mode":"off"}')

    def test_missing_header_empty_and_omitted_previews_reject(self):
        for preview in (None,dict(self.preview,status='budget_too_small'),dict(self.preview,cards=[]),dict(self.preview,coverage=dict(omitted=1))):
            with self.subTest(preview=preview),self.assertRaises(ValueError):inclusion_change(preview,'Use current preview','reject',self.config)
        partial=dict(self.preview,coverage=dict(omitted=1))
        self.assertEqual(json.loads(inclusion_change(partial,'Use current preview','allow',self.config))['omission_policy'],'allow')

    def test_unknown_action_and_corrupt_current_setting_are_explicit(self):
        with self.assertRaises(ValueError):inclusion_change(None,'Unknown','reject',self.config)
        with self.assertRaises(ValueError):inclusion_change(None,'Off (keep selection)','reject','bad')

    def test_readable_evidence_separates_current_failure_and_older_accounting(self):
        value=dict(current_setting={'mode':'off'},latest_preparation=dict(status='rejected',reason='changed',inference_request_id='new'),last_accounted=dict(status='assembled',reason='selected_metadata'),accounted_request_id='old')
        text=readable_inclusion(value)
        for phrase in ('CURRENT EXPORTED SETTING','LATEST PREPARATION / REJECTION','LAST ACCOUNTED REQUEST','Request: new','Request: old','do not prove'):self.assertIn(phrase,text)

    def test_readable_before_and_proposed_values_and_omissions(self):
        value=dict(preview_coverage=dict(selected=2,included=1,omitted=1,omissions=[dict(source_id='omitted-id',reason='card_limit')]),
            receipt=dict(transaction=dict(operation='preview',status='previewed',changes=[dict(before_value='{"mode":"off"}',projected_value=self.config,apply_timing='next_model_request')])) )
        text=readable_inclusion(value)
        for phrase in ('BEFORE','PROPOSED','Mode: off','Mode: selected','Omitted omitted-id: card_limit','next_model_request'):self.assertIn(phrase,text)

    def test_readable_unknown_and_retained_off_selection(self):
        self.assertIn('Unknown',describe_configuration(None))
        retained=inclusion_change(None,'Off (keep selection)','reject',self.config)
        self.assertIn('selection retained',describe_configuration(retained))


class SettingsResultObserverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source=ast.parse(Path('aurora2_control_panel.py').read_text(encoding='utf-8-sig'))
        panel=next(n for n in source.body if isinstance(n,ast.ClassDef) and n.name=='AuroraControlPanel')
        method=next(n for n in panel.body if isinstance(n,ast.FunctionDef) and n.name=='_handle_settings_transaction_result')
        scope=dict(copy=copy,extract_settings_transaction_receipt=lambda outer:outer.get('tx'),short=lambda v,n:str(v),CONTROL_PANEL_SETTINGS_SUCCESS_STATUSES={'previewed','applied','applied_noop','rolled_back'})
        exec(compile(ast.Module(body=[method],type_ignores=[]),'panel-receipt-contract','exec'),scope)
        cls.handle=staticmethod(scope[method.name])

    def setUp(self):
        self.observed=[];self.status=[];self.activity=[]
        self.app=SimpleNamespace(settings_transaction_pending=dict(request_id='r1',request={'transaction_id':'t1'},operation='preview',result_callback=self.observed.append,inline_results=True),
            settings_transaction_status_var=SimpleNamespace(set=self.status.append),mark_operator_activity=self.activity.append,_set_settings_transaction_button_states=lambda state:None,
            state_cache={},settings_transaction_last_receipt={'old':True},settings_transaction_last_rollback_handle='',after=lambda *args:None,refresh_now=lambda:None)
        self.tx=dict(transaction_id='t1',operation='preview',status='previewed',changes=[],before_version='v1',after_version='v1')

    def result(self,**kwargs):return dict(request_id='r1',receipt={'tx':dict(self.tx,**kwargs)},error='')

    def test_unsolicited_and_foreign_request_ignored(self):
        result=self.result();result['request_id']='foreign';self.handle(self.app,result)
        self.assertFalse(self.observed);self.assertIsNotNone(self.app.settings_transaction_pending)
        self.app.settings_transaction_pending=None;self.handle(self.app,self.result());self.assertFalse(self.observed)

    def test_foreign_inner_identity_becomes_unknown_without_replay(self):
        for field in ('transaction_id','operation'):
            self.setUp();self.handle(self.app,self.result(**{field:'foreign'}))
            self.assertIsNone(self.app.settings_transaction_pending);self.assertIsNone(self.observed[0]['transaction'])
            self.assertIn('unknown',self.observed[0]['error']);self.assertEqual(self.app.settings_transaction_last_receipt,{'old':True})

    def test_exact_receipt_callback_is_copied_and_once(self):
        result=self.result();self.handle(self.app,result)
        self.assertEqual(self.observed[0]['transaction'],self.tx);self.observed[0]['transaction']['status']='tampered'
        self.assertEqual(self.app.settings_transaction_last_receipt['status'],'previewed')
        self.handle(self.app,result);self.assertEqual(len(self.observed),1)

    def test_timeout_notifies_unknown_without_claiming_success(self):
        self.handle(self.app,dict(request_id='r1',receipt={},error='timeout'))
        self.assertIsNone(self.observed[0]['transaction']);self.assertEqual(self.app.settings_transaction_last_receipt,{'old':True})
        self.assertIsNone(self.app.settings_transaction_pending)

    def test_closed_or_broken_observer_does_not_lose_common_receipt(self):
        def broken(value):raise RuntimeError('synthetic')
        self.app.settings_transaction_pending['result_callback']=broken
        self.handle(self.app,self.result())
        self.assertEqual(self.app.settings_transaction_last_receipt['status'],'previewed')
        self.assertIn('RuntimeError',self.activity[0])


if __name__=='__main__':unittest.main()
