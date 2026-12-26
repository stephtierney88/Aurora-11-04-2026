import copy
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import aurora_context_coordination as coordination
from aurora_summary_context import SummaryWorkspace, digest, encode_command, parse_command
from aurora_runtime_work import CancellationDomain, WorkCancelled


class CoordinationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='aurora-coordination-unit-')
        self.addCleanup(self.temp.cleanup)
        self.store=SummaryWorkspace(Path(self.temp.name)/'context')
        self.history=[dict(message_id=f'{i:032x}',role='user',content={'type':'text','text':text},Exemption=exemption)
            for i,text,exemption in [(1,'Init','Init'),(2,'pinned','Pinned'),(3,'earlier work','None'),(4,'latest work','None')]]
        self.before=copy.deepcopy(self.history)
        self.runtime=SimpleNamespace(init_prompt='loaded init',agent_state=SimpleNamespace(tasks_list=[],notes=['current objective']),
            GOAL_LOCK=threading.RLock(),HISTORY_LOCK=threading.RLock(),runtime_state={},MESSAGE_POLICY_MODE='legacy',
            COMMAND_WORK=CancellationDomain(),MODEL_WORK=CancellationDomain(),WorkCancelled=WorkCancelled,
            get_chat_history_store=lambda:self.history,ensure_message_ids=lambda rows:None,
            require_runtime_setting_unlocked=lambda *args:None,invalidate_responses_history=lambda *args,**kwargs:None,
            CONVERSATION_ARCHIVE=SimpleNamespace(observe=lambda *args,**kwargs:None))
        def publish(proposed, operation, **kwargs):
            if kwargs.get('check'):kwargs['check']()
            self.history[:]=proposed
            return {'mode':'legacy','status':'not_recorded'}
        self.runtime.publish_chat_history=publish
        self.calls=[]

    def provider(self,runtime,text,config,**kwargs):
        self.calls.append((text,copy.deepcopy(config)))
        return 'candidate '+str(len(self.calls)),dict(input_sha256=digest(text),requested_model=config['model'],
            provider_model='fixture-astra',model_generation=runtime.MODEL_WORK.current().generation,usage={'total_tokens':5})

    def prepare(self,**options):
        result={}
        coordination.prepare_bundle(self.runtime,self.store,options,True,result,self.provider)
        return result

    def apply(self,pair,**options):
        result={}
        coordination.apply_bundle(self.runtime,self.store,dict(source_id=pair['source_id'],expected_version=pair['frozen_version'],**options),result)
        return result

    def test_two_separate_calls_same_evidence_no_active_changes(self):
        pair=self.prepare(handoff_instructions='Current state only.')
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.calls[0][0],self.calls[1][0])
        self.assertNotEqual(self.calls[0][1]['instructions'],self.calls[1][1]['instructions'])
        self.assertEqual(self.calls[1][1]['instructions'],'Current state only.')
        self.assertIn('current objective',self.calls[0][0])
        self.assertNotIn('loaded init',self.calls[0][0])
        self.assertEqual(self.history,self.before)
        self.assertEqual(len(self.store.snapshot()['records']),4)
        self.assertEqual(pair['effect_status'],'reference_only')

    def test_apply_preserves_protected_and_read_only_and_exposes_stats(self):
        pair=self.prepare(read_scope='filtered_history',keep_recent=1)
        applied=self.apply(pair)
        self.assertEqual(self.history[:2],self.before[:2])
        self.assertEqual(self.history[-1],self.before[-1])
        self.assertEqual([r.get('coordinated_role') for r in self.history[2:4]],['summary','handoff'])
        self.assertEqual(applied['removed_count'],1)
        self.assertEqual(self.store.attachments(),[])
        self.assertEqual(self.runtime.init_prompt,'loaded init')
        self.assertIn('handoff_source_id',applied['compaction_stats'])

    def test_managed_display_refresh_preserved_but_metadata_change_rejected(self):
        managed=dict(message_id='runtime:pinned-information',role='system',Exemption='PinnedInfo',content='old projection',timestamp='old',token_count=5)
        self.history.insert(2,managed)
        pair=self.prepare()
        managed.update(content='refreshed receipt projection',timestamp='new',token_count=9)
        self.apply(pair)
        self.assertIn(managed,self.history)
        pair=self.prepare()
        next(r for r in self.history if r['message_id']==managed['message_id'])['protect_compaction']=True
        with self.assertRaisesRegex(ValueError,'Frozen context changed'):self.apply(pair)

    def test_worker_projection_reposition_does_not_stale_authored_history(self):
        managed=dict(message_id='runtime:pinned-information',role='system',Exemption='PinnedInfo',content='projection')
        self.history.insert(1,managed)
        pair=self.prepare()
        self.history.remove(managed);self.history.insert(len(self.history)-1,managed)
        self.apply(pair)
        self.assertIn(managed,self.history)

    def test_preview_has_no_provider_or_records(self):
        result=self.prepare(preview_only=True)
        self.assertEqual(result['planned_model_calls'],2)
        self.assertFalse(self.calls)
        self.assertEqual(self.store.snapshot()['records'],[])
        self.assertEqual(self.history,self.before)

    def test_second_call_failure_leaves_only_reference_material(self):
        original_provider=self.provider
        def fail(*args,**kwargs):
            if self.calls:raise RuntimeError('provider unavailable')
            return original_provider(*args,**kwargs)
        self.provider=fail
        with self.assertRaisesRegex(RuntimeError,'provider unavailable'):self.prepare()
        self.assertEqual(self.history,self.before)
        self.assertEqual([r['kind'] for r in self.store.snapshot()['records']].count('context_bundle'),0)

    def test_changed_state_rejects_apply(self):
        for field in ('history','memory','init','policy','workspace'):
            with self.subTest(field=field):
                pair=self.prepare()
                if field=='history':self.history[-1]['content']['text']+=' changed'
                elif field=='memory':self.runtime.agent_state.notes.append('new objective')
                elif field=='init':self.runtime.init_prompt+=' updated'
                elif field=='policy':self.runtime.MESSAGE_POLICY_MODE='explicit'
                else:
                    state=self.store._load();state['config']['instructions']+=' revised';self.store._publish(state)
                expected=copy.deepcopy(self.history)
                with self.assertRaisesRegex(ValueError,'Frozen context changed'):self.apply(pair)
                self.assertEqual(self.history,expected)

    def test_mid_preparation_change_refuses_complete_pair(self):
        original_provider=self.provider
        def changed(*args,**kwargs):
            result=original_provider(*args,**kwargs)
            self.runtime.agent_state.notes.append('changed')
            return result
        self.provider=changed
        with self.assertRaisesRegex(ValueError,'Frozen context changed'):self.prepare()
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.history,self.before)

    def test_cancellation_between_calls(self):
        original_provider=self.provider
        def cancelled(*args,**kwargs):
            result=original_provider(*args,**kwargs)
            self.runtime.COMMAND_WORK.cancel('fixture stop')
            return result
        self.provider=cancelled
        with self.assertRaises(WorkCancelled):self.prepare()
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.history,self.before)

    def test_model_cancel_after_second_result_refuses_pair(self):
        original_provider=self.provider
        def cancelled(*args,**kwargs):
            result=original_provider(*args,**kwargs)
            if len(self.calls)==2:self.runtime.MODEL_WORK.cancel('fixture model stop')
            return result
        self.provider=cancelled
        with self.assertRaises(WorkCancelled):self.prepare()
        self.assertFalse(any(r['kind']=='context_bundle' for r in self.store.snapshot()['records']))

    def test_candidate_tamper_rejected(self):
        pair=self.prepare()
        path=self.store.root/(pair['candidate_ids']['handoff']+'.json')
        record=json.loads(path.read_text(encoding='utf-8'));record['text']='tampered'
        path.write_text(json.dumps(record),encoding='utf-8')
        with self.assertRaises(ValueError):self.apply(pair)
        self.assertEqual(self.history,self.before)

    def test_explicit_generated_system_source_change_rejects_apply(self):
        self.runtime.build_base_system_prompt=lambda **kwargs:'initial generated system'
        pair=self.prepare(include_system_prompt=True)
        self.runtime.build_base_system_prompt=lambda **kwargs:'changed generated system'
        with self.assertRaisesRegex(ValueError,'Selected source version changed'):self.apply(pair)
        self.assertEqual(self.history,self.before)

    def test_selected_source_missing_after_prepare_rejects_apply(self):
        source=self.store.create('evidence','selected source')
        pair=self.prepare(source_ids=[source['id']])
        (self.store.root/(source['id']+'.json')).unlink()
        with self.assertRaises((OSError,ValueError)):self.apply(pair)
        self.assertEqual(self.history,self.before)

    def test_missing_candidate_and_wrong_version_rejected(self):
        pair=self.prepare()
        with self.assertRaises(ValueError):
            coordination.apply_bundle(self.runtime,self.store,dict(source_id=pair['source_id'],expected_version='0'*64),{})
        (self.store.root/(pair['candidate_ids']['handoff']+'.json')).unlink()
        with self.assertRaises((ValueError,OSError)):self.apply(pair)
        self.assertEqual(self.history,self.before)

    def test_duplicate_protection_survives_history_reset_and_store_reopen(self):
        pair=self.prepare();self.apply(pair)
        self.history[:]=copy.deepcopy(self.before)
        self.store=SummaryWorkspace(self.store.root)
        with self.assertRaisesRegex(ValueError,'already has a publication attempt'):self.apply(pair)
        self.assertEqual(self.history,self.before)

    def test_claim_failure_prevents_history_publication(self):
        pair=self.prepare()
        with patch.object(coordination,'write_claim',side_effect=OSError('disk unavailable')):
            with self.assertRaises(OSError):self.apply(pair)
        self.assertEqual(self.history,self.before)

    def test_completion_marker_failure_reports_applied_and_blocks_retry(self):
        pair=self.prepare();write=coordination.write_claim
        def partial(path,value,**kwargs):
            if not kwargs.get('exclusive'):raise OSError('disk full')
            return write(path,value,**kwargs)
        with patch.object(coordination,'write_claim',side_effect=partial):result=self.apply(pair)
        self.assertEqual(result['effect_status'],'applied')
        self.assertTrue(result['warnings'])
        with self.assertRaisesRegex(ValueError,'publication attempt'):self.apply(pair)

    def test_empty_replacement_is_reference_only(self):
        pair=self.prepare(replace_message_ids=[])
        with self.assertRaisesRegex(ValueError,'Nothing replaceable'):self.apply(pair)
        self.assertEqual(self.history,self.before)

    def test_parser_legacy_and_opt_in(self):
        self.assertEqual(parse_command('AURORA_COMPACTION',[]),{})
        for options in [dict(coordinated=True),dict(coordinated=True,handoff_instructions='focus')]:
            command=encode_command('AURORA_COMPACTION',**options)
            self.assertEqual(parse_command('AURORA_COMPACTION',[command.split('(',1)[1][:-1]]),options)
        for options in [dict(coordinated='true'),dict(handoff_instructions='focus'),dict(coordinated=True,handoff_instructions='x'*8001)]:
            command=encode_command('AURORA_COMPACTION',**options)
            with self.assertRaises(ValueError):parse_command('AURORA_COMPACTION',[command.split('(',1)[1][:-1]])


if __name__=='__main__':unittest.main()
