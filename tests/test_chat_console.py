"""Read-only console contracts/owner/CLI checks in isolated Chat fixtures."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import aurora_chat_console as console
import aurora_cli
from aurora_chat_catalog import ChatCatalog
from aurora_chat_runtime import prepare_plan
from aurora_execution_history import canonical
from aurora_runtime_work import WorkCancelled
from tests import test_chat_operator as fixtures


class ConsoleGrammarTests(unittest.TestCase):
    def test_text_and_structured_forms_normalize_identically(self):
        cases=[('help',dict(operation='help',arguments={})),('targets 1 2',dict(operation='targets',arguments=dict(offset=1,limit=2)))]
        for text,structured in cases:
            self.assertEqual(console.parse_console_request(text),console.parse_console_request(structured))
            self.assertEqual(console.parse_console_request(json.dumps(structured)),console.parse_console_request(structured))

    def test_unknown_raw_batches_and_malformed_fields_are_inert(self):
        for value in ('TASK_STOP()','targets; SHUTDOWN_RUNTIME()','targets\nhelp','read','targets 0 99',
                      '{"operation":"help","operation":"targets","arguments":{}}',
                      dict(operation='inspect',arguments=dict(targets=[])),dict(operation='help',arguments=dict(shell='anything')),
                      dict(operation='targets',arguments=dict(limit=True))):
            with self.subTest(value=value),self.assertRaises(ValueError):console.parse_console_request(value)

    def test_caps_actor_and_required_arguments_are_discoverable(self):
        data=console.console_capabilities();self.assertEqual(len(data['operations']),8)
        self.assertTrue(all(x['actor']=='operator_only' for x in data['operations']));self.assertFalse(data['model_tool'])
        self.assertFalse(data['workspace_execution']);self.assertIn('targets',next(x for x in data['operations'] if x['operation']=='inspect')['required'])
        self.assertLess(len(console.console_capabilities('history')['operations']),8)


class ChatConsoleTests(unittest.TestCase):
    def setUp(self):
        self.base=fixtures.OperatorTests();self.base.setUp();self.addCleanup(self.base.doCleanups)
        self.rt=self.base.rt;self.owner=self.base.base.catalog;self.serial=0
        self.state=self.base.call('console_open')['readback'];self.cid=self.state['console_id'];self.core=self.base.service.console

    def run_command(self,request,request_id=None):
        self.serial+=1
        return self.base.call('console_request',console_id=self.cid,request_id=request_id or 'read-'+str(self.serial),request=request)

    def record(self,op,**args):return self.run_command(dict(operation=op,arguments=args))['readback']['record']

    def targets(self):return self.record('targets')['data']['entries']

    def seed(self,chat=None,text='PRIVATE ORIGINAL'):
        chat=chat or self.base.base.a;q=self.owner.open_inputs(chat);h=self.owner.open_history(chat)
        self.serial+=1;identity=dict(client_id='seed363',request_id=str(self.serial),message_id=str(self.serial))
        row=q.enqueue(text,identity=identity,plan=prepare_plan(self.rt,self.owner,chat))['receipt']
        ref=h.record_input(row['entry_id'],row['version']);return h,ref

    def test_open_is_idempotent_state_is_volatile_and_catalog_close_invalidates(self):
        same=self.base.call('console_open')['readback'];self.assertEqual(same['console_id'],self.cid)
        self.record('draft',text='unfinished',expected_revision=0)
        self.assertEqual(self.base.call('console_open')['readback']['draft'],'unfinished')
        self.base.call('close')
        with self.assertRaises(console.ConsoleUnavailable):self.core.state()
        self.assertFalse(self.base.calls if hasattr(self.base,'calls') else self.base.base.calls)

    def test_model_actor_cannot_open_or_use_console(self):
        before=self.core.state()
        self.assertFalse(self.base.call('console_request',is_user=False,console_id=self.cid,request_id='model',request='targets')['success'])
        self.assertFalse(self.base.call('console_open',is_user=False)['success'])
        self.assertEqual(self.core.state(),before)

    def test_missing_owner_stale_session_and_console_do_not_reopen(self):
        self.assertFalse(self.base.call('console_state',console_id='f'*32)['success'])
        self.assertFalse(self.base.call('console_state',session_id='old',console_id=self.cid)['success'])
        self.base.call('console_close',console_id=self.cid)
        self.assertFalse(self.base.call('console_state',console_id=self.cid)['success']);self.assertIsNone(self.base.service.console)
        new=self.base.call('console_open')['readback'];self.assertNotEqual(new['console_id'],self.cid);self.assertEqual(new['draft'],'')
        self.base.call('close');self.assertFalse(self.base.call('console_open',owner_id='owner346')['success']);self.assertIsNone(self.base.service.owner)

    def test_discovery_does_not_open_slots_or_expose_paths(self):
        before_inputs=dict(self.owner._inputs);before_histories=dict(self.owner._histories)
        with patch.object(self.owner,'open_history',side_effect=AssertionError('history initialized')),patch.object(self.owner,'open_inputs',side_effect=AssertionError('queue initialized')):
            entries=self.targets()
            result=self.record('inspect',targets=[e['target'] for e in entries],fields=['identity','preferences','context','history','queue'])
        self.assertEqual(result['status'],'ok');self.assertNotIn(str(self.owner.root),json.dumps(result))
        self.assertEqual(self.owner._histories,before_histories);self.assertEqual(self.owner._inputs,before_inputs)
        self.assertEqual(result['data']['observations'][1]['fields']['queue']['reason'],'input_owner_not_open')
        self.assertEqual(result['data']['observations'][0]['fields']['history']['reason'],'history_owner_not_open')

    def test_target_query_pages_and_handles_are_stable(self):
        first=self.record('targets',offset=0,limit=1);second=self.record('targets',offset=1,limit=1)
        self.assertEqual(first['data']['total'],2);self.assertEqual(first['data']['omitted_after'],1)
        self.assertNotEqual(first['data']['entries'][0]['target'],second['data']['entries'][0]['target'])
        self.assertEqual(self.record('targets',query='A')['data']['entries'][0]['target'],first['data']['entries'][0]['target'])

    def test_foreign_and_changed_handles_refuse(self):
        target=self.targets()[0]['target'];bad=target[:-1]+('0' if target[-1]!='0' else '1')
        result=self.record('inspect',targets=[bad]);self.assertEqual(result['status'],'unavailable')
        self.assertNotIn('PRIVATE',str(result))
        with ChatCatalog(self.base.base.root/'other',legacy_root=self.base.base.root/'legacy',allow_settings=True) as other:
            other.create('Other',request_id='a');foreign=console.ChatReadConsole(other,prepare_plan=self.rt.prepare_scoped_chat_plan)
            try:
                r=foreign.run('inspect',dict(operation='inspect',arguments=dict(targets=[target])))
                self.assertEqual(r['decision'],'rejected')
            finally:foreign.close()

    def test_metadata_inspect_is_bounded_and_does_not_include_context_bodies(self):
        h,_=self.seed();h.save_context(dict(instructions='PRIVATE INSTRUCTION',references=[dict(label='Note',text='PRIVATE REFERENCE')]),expected_version=h.context()['version'],request_id='context')
        target=self.targets()[0]['target'];result=self.record('inspect',targets=[target],fields=['identity','route','context','history','queue'])
        self.assertEqual(result['status'],'ok');text=json.dumps(result)
        for secret in ('PRIVATE ORIGINAL','PRIVATE INSTRUCTION','PRIVATE REFERENCE'):self.assertNotIn(secret,text)
        self.assertFalse(result['data']['observations'][0]['fields']['context']['bodies_included'])
        self.assertFalse(self.base.base.calls)

    def test_observation_version_rejects_changed_preferences_without_substitution(self):
        target=self.targets()[0]['target'];first=self.record('inspect',targets=[target]);version=first['data']['version']
        state=self.owner.settings.inspect(self.base.base.a)
        self.owner.settings.save(self.base.base.a,{'auth.mode':'api_key'},expected_version=state['version'],request_id='changed')
        stale=self.record('inspect',targets=[target],expected_version=version)
        self.assertEqual(stale['status'],'unavailable');self.assertEqual(stale['data']['reason'],'observation_version_changed')
        self.assertNotEqual(self.record('inspect',targets=[target])['data']['version'],version)

    def test_exact_history_original_matches_existing_operator_projection(self):
        h,ref=self.seed(text='ABC'*1200);target=self.targets()[0]['target']
        page=self.record('history',target=target,after=0,limit=1);self.assertEqual(len(page['data']['entries']),1)
        fields=dict(event_id=ref['event_id'],event_hash=ref['event_hash'],offset=2,limit=5)
        result=self.record('read',target=target,**fields)
        legacy=self.base.call('read_original',chat_id=self.base.base.a,**fields)['readback']
        self.assertEqual(result['data'],legacy);self.assertEqual(result['data']['text'],'CABCA')
        self.assertFalse(result['included_in_model_context'])
        _,other=self.seed(chat=self.base.base.b,text='OTHER PRIVATE')
        denied=self.record('read',target=target,event_id=other['event_id'],event_hash=other['event_hash'])
        self.assertEqual(denied['status'],'unavailable');self.assertNotIn('OTHER PRIVATE',str(denied))

    def test_existing_read_handles_missing_history_and_bad_hash_explicitly(self):
        target=self.targets()[0]['target']
        self.assertEqual(self.record('history',target=target)['data']['reason'],'history_owner_not_open')
        _,ref=self.seed()
        result=self.record('read',target=target,event_id=ref['event_id'],event_hash='0'*64)
        self.assertEqual(result['status'],'unavailable');self.assertNotIn('PRIVATE',str(result))

    def test_request_duplicates_return_exact_snapshot_and_changed_intent_conflicts(self):
        first=self.run_command('targets','same');saved=first['readback']['record']
        self.owner.create('Later',request_id='later')
        again=self.run_command(dict(operation='targets',arguments={}),'same')
        self.assertTrue(again['readback']['duplicate_suppressed']);self.assertEqual(again['readback']['record'],saved)
        self.assertFalse(again['readback']['current_source_rechecked'])
        self.assertFalse(self.run_command('help','same')['success']);self.assertEqual(self.core.state()['requests'],1)

    def test_export_is_exact_historical_data_and_does_not_mutate_context(self):
        h,_=self.seed();before=h.inspect();result=self.record('inspect',targets=[self.targets()[0]['target']])
        exported=self.record('export',result_id=result['result_id'])
        self.assertEqual(exported['data']['source_result'],result);self.assertFalse(exported['data']['files_written']);self.assertFalse(exported['data']['sent'])
        self.assertFalse(exported['data']['included_in_model_context']);self.assertEqual(h.inspect(),before)
        nested=self.record('export',result_id=exported['result_id']);self.assertEqual(nested['status'],'unavailable')

    def test_local_selection_and_draft_use_cas_without_runtime_changes(self):
        target=self.targets()[0]['target'];before=self.owner.settings.inspect(self.base.base.a)
        self.assertEqual(self.record('select',target=target,expected_revision=0)['status'],'ok')
        self.assertEqual(self.record('draft',text='Unfinished',expected_revision=1)['status'],'ok')
        stale=self.record('draft',text='Overwrite',expected_revision=1);self.assertEqual(stale['status'],'unavailable')
        self.assertEqual(self.core.state()['draft'],'Unfinished');self.assertEqual(self.core.state()['selected'],target)
        self.assertEqual(self.owner.settings.inspect(self.base.base.a),before);self.assertFalse(self.base.base.calls)

    def test_late_draft_callback_cannot_overwrite_newer_local_draft(self):
        calls=0
        def check():
            nonlocal calls
            calls+=1
            if calls==2:self.core.run('newer',dict(operation='draft',arguments=dict(text='new',expected_revision=0)))
        result=self.core.run('older',dict(operation='draft',arguments=dict(text='old',expected_revision=0)),check=check)
        self.assertEqual(result['decision'],'rejected');self.assertEqual(self.core.state()['draft'],'new')

    def test_close_during_read_never_publishes_late_result(self):
        target=self.targets()[0]['target'];calls=0
        def check():
            nonlocal calls
            calls+=1
            if calls==3:self.core.close()
        with self.assertRaises(console.ConsoleUnavailable):self.core.run('late',dict(operation='inspect',arguments=dict(targets=[target])),check=check)
        self.assertFalse(self.core._results);self.assertFalse(self.core._requests)

    def test_cancellation_retains_a_cancelled_result_without_retry(self):
        target=self.targets()[0]['target'];calls=0
        def check():
            nonlocal calls
            calls+=1
            if calls==3:raise WorkCancelled('fixture cancellation')
        request=dict(operation='inspect',arguments=dict(targets=[target]))
        with self.assertRaises(WorkCancelled):self.core.run('cancelled',request,check=check)
        again=self.core.run('cancelled',request)
        self.assertTrue(again['duplicate_suppressed']);self.assertEqual(again['record']['status'],'cancelled')

    def test_result_size_and_session_capacity_preserve_prior_ids(self):
        before=self.core.state()['requests']
        with patch.object(console,'MAX_REQUESTS',before+1):
            first=self.run_command('help','capacity')
            with self.assertRaises(console.ConsoleUnavailable):self.core.run('another','help')
            self.assertTrue(self.core.run('capacity','help')['duplicate_suppressed'])
        with patch.object(self.core,'_read',return_value=dict(large='x'*20000)):
            result=self.run_command('help','large')['readback']['record']
        self.assertEqual(result['data']['reason'],'result_byte_bound_exceeded')
        self.assertLess(len(canonical(result)),console.MAX_RESULT_BYTES)
        with patch.object(console,'MAX_SESSION_BYTES',self.core._bytes):
            with self.assertRaises(console.ConsoleUnavailable):self.core.run('byte-full','help')

    def test_result_snapshots_detach_and_unknown_ids_fail_without_new_request(self):
        result=self.record('help');original=deepcopy(result);result['data']['operations'].clear()
        retrieved=self.base.call('console_result',console_id=self.cid,result_id=original['result_id'])['readback']
        self.assertEqual(retrieved['record'],original);before=self.core.state()['requests']
        self.assertFalse(self.base.call('console_result',console_id=self.cid,result_id='console-result-'+'f'*64)['success'])
        self.assertEqual(self.core.state()['requests'],before)

    def test_nested_callbacks_reserve_capacity_before_reading(self):
        def read(request,check):
            level=request['arguments']['query']
            if level=='':self.core.run('nested',dict(operation='help',arguments=dict(query='nested')))
            else:
                with self.assertRaisesRegex(console.ConsoleUnavailable,'capacity'):
                    self.core.run('overflow','help')
            return dict(level=level)
        with patch.object(console,'MAX_SESSION_BYTES',2*console.MAX_EXPORT_BYTES),patch.object(self.core,'_read',side_effect=read):
            self.assertEqual(self.core.run('outer','help')['decision'],'completed')
        self.assertEqual(self.core.state()['requests'],2);self.assertEqual(self.core.state()['pending_reserved_bytes'],0)

    def test_read_console_leaves_journals_context_and_queue_unchanged(self):
        h,_=self.seed();target=self.targets()[0]['target'];before_history=h.inspect();before_queue=self.base.base.q.inspect()
        journal=self.owner.root/'aurora_mutation_admission_log.jsonl';before=journal.read_bytes()
        with patch('aurora_chat_runtime.run_input',side_effect=AssertionError('model run')),patch('aurora_direct_routes.DirectRoutes.submit',side_effect=AssertionError('direct run')):
            self.record('inspect',targets=[target],fields=list(console.FIELDS));self.record('history',target=target)
        self.assertEqual(h.inspect(),before_history);self.assertEqual(self.base.base.q.inspect(),before_queue);self.assertEqual(journal.read_bytes(),before)
        self.assertFalse(self.base.base.calls)

    def test_cli_request_file_uses_existing_operator_bridge(self):
        value=dict(action='console_request',session_id='session346',owner_id=self.base.service.owner_id,console_id=self.cid,request_id='cli',request='help')
        path=self.base.base.root/'console-request.json';path.write_text(json.dumps(value))
        args=SimpleNamespace(root=self.base.base.root,request_file=path)
        with patch('aurora_cli.build_operator_status',return_value={'runtime':{'running':True}}),patch('aurora_cli.submit_command',return_value=0) as submit:
            self.assertEqual(aurora_cli.chats_command(args),0)
        command=submit.call_args.args[1]
        from aurora_chat_operator import execute
        result=execute(self.rt,[command.split('(',1)[1][:-1]],True)
        self.assertTrue(result['success']);self.assertEqual(result['readback']['record']['operation'],'help')


if __name__=='__main__':unittest.main()
