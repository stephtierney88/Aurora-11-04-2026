"""Fixed local runtime command integration; no provider, capture or input."""
import ast
from copy import deepcopy
import hashlib
import json
import os
import queue
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import aurora_direct_runtime as direct
from aurora_runtime_work import CancellationDomain, WorkCancelled
from aurora_task_continuation import CommandReadbacks
from aurora_command_contracts import validate_command_arguments, describe_command_contract, command_failure_stops_batch
from tests.test_direct_contract import binding, request, wire
from tests.test_direct_process_lifecycle import open_exact

ROOT=Path(__file__).resolve().parents[1]
OWNED=[];PROCESSES=[]


@unittest.skipUnless(os.name=='nt','Windows-qualified direct tools')
class DirectRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='aurora-direct-runtime-273-');self.root=Path(self.tmp.name)
        OWNED.append(str(self.root));self.workspace=self.root/'workspace';self.workspace.mkdir()
        self.state=self.root/'receipts';self.state.mkdir();self.policy=self.root/'policy.json'
        self.b=binding();self.b.update(workspace_root=str(self.workspace),executables=[dict(id='python',path=sys.executable)])
        self.policy.write_bytes(wire(self.b));self.services=[];self.messages=[];self.published=[]
        self.domain=CancellationDomain()
        self.runtime=SimpleNamespace(DIRECT_TOOLS=None,COMMAND_WORK=self.domain,WorkCancelled=WorkCancelled,
            COMMAND_READBACKS=CommandReadbacks(),READBACK_SCOPE='reviewed',TASK_CONTINUATION_MODE='bounded',
            require_runtime_setting_unlocked=lambda *a:None,service_runtime_control_during_model_wait=lambda:None,
            sanitize_sensitive_payload=deepcopy,display_message=lambda *a:self.messages.append(a),
            publish_command_discovery=lambda *a:self.published.append(a))
        self.addCleanup(self.cleanup)

    def cleanup(self):
        import _winapi
        for service in self.services:self.assertTrue(service.close())
        log=self.state/'aurora_mutation_admission_log.jsonl'
        if log.exists():
            for line in log.read_text().splitlines():
                r=json.loads(line)
                if r.get('event')=='mutation_progress' and r['progress']['progress_id']=='direct_process_registered':
                    row=r['progress']['payload']['process'];PROCESSES.append(row)
                    handle=open_exact(row)
                    if handle is not None:
                        try:self.assertEqual(_winapi.WaitForSingleObject(handle,3000),0)
                        finally:_winapi.CloseHandle(handle)
        self.tmp.cleanup();self.assertFalse(self.root.exists())

    def select(self, **kw):
        service=direct.selected_runtime(self.policy,self.state,**kw);self.services.append(service)
        self.runtime.DIRECT_TOOLS=service;return service

    def read_request(self, data=b'known selected text', **payload):
        (self.workspace/'input.txt').write_bytes(data);r=request()
        r['payload'].update(path='input.txt',expected_sha256=hashlib.sha256(data).hexdigest(),**payload);return r

    def process_request(self, code="print('selected result')"):
        r=request('run_process');r['payload'].update(argv=['-I','-S','-c',code],environment={},timeout_seconds=4)
        return r

    def invoke(self, name, args=(), user=False):return direct.execute(self.runtime,name,args,user)
    def run_request(self,r):return self.invoke('RUN_DIRECT_TOOL',[wire(r).decode()])

    def test_default_off_no_owner_or_request(self):
        self.assertIsNone(direct.selected_runtime())
        self.assertFalse(self.invoke('SHOW_DIRECT_TOOLS')['readback']['enabled'])
        self.assertFalse(self.run_request(self.read_request())['success']);self.assertEqual(list(self.state.iterdir()),[])

    def test_startup_selection_is_inert_and_frozen(self):
        service=self.select();self.policy.write_text('{}')
        self.assertIsNone(service.owner);self.assertIsNone(service.executor)
        shown=self.invoke('SHOW_DIRECT_TOOLS');self.assertTrue(shown['success'],shown)
        template=shown['readback']['request_template'];template.update(request_id='request-a',job_id='job-a',
            operation='read_file',payload=self.read_request()['payload'])
        direct.parse_arguments('RUN_DIRECT_TOOL',[wire(template).decode()])
        self.assertTrue(self.run_request(self.read_request())['success'])
        self.assertEqual(service.status()['binding']['agent_id'],'agent-a')

    def test_partial_selection_unrelated_or_overlapping_storage_reject(self):
        with self.assertRaises(ValueError):direct.selected_runtime(self.policy,None)
        with self.assertRaises(ValueError):direct.selected_runtime(self.policy,self.workspace)
        with self.assertRaises(ValueError):direct.selected_runtime(self.policy,self.state,reserved_roots=(self.root,))
        (self.state/'keep.txt').write_text('user file')
        with self.assertRaises(ValueError):self.select()
        self.assertEqual((self.state/'keep.txt').read_text(),'user file')

    def test_replaced_receipt_directory_rejects_without_execution(self):
        service=self.select();self.state.rename(self.root/'old');self.state.mkdir()
        value=self.run_request(self.read_request());self.assertFalse(value['success']);self.assertIsNone(service.owner)

    def test_exact_read_page_and_stale_handle_rejection(self):
        self.select();r=self.read_request(b'abc'*600,limit=1000)
        result=self.run_request(r);self.assertTrue(result['success'],result)
        page=result['readback']['output'];self.assertEqual(page['end'],512)
        second=self.invoke('READ_DIRECT_OUTPUT',['request-a',page['sha256'],'512','488'])
        self.assertEqual(second['readback']['output']['text'],('abc'*600)[512:1000])
        self.assertFalse(self.invoke('READ_DIRECT_OUTPUT',['wrong',page['sha256'],'0'])['success'])
        self.assertFalse(self.invoke('READ_DIRECT_OUTPUT',['request-a','0'*64,'0'])['success'])

    def test_binary_empty_and_unicode_output_are_bounded(self):
        self.select()
        for n,data in enumerate((b'',b'\xff\0binary','地図😀'.encode()*80)):
            r=self.read_request(data);r['request_id']=f'request-{n}'
            result=self.run_request(r);self.assertTrue(result['success'],result)
            page=result['readback']['output'];self.assertLessEqual(page['end'],512)
            self.assertIn(page['encoding'],('utf-8','base64'))

    def test_small_readback_rejects_before_dispatch_and_expanded_page_keeps_handle(self):
        service=self.select();r=self.read_request(b'\0'*1000,limit=1000)
        self.runtime.COMMAND_READBACKS=CommandReadbacks(record_chars=2048)
        self.assertFalse(self.run_request(r)['success']);self.assertIsNone(service.owner)
        self.runtime.COMMAND_READBACKS=CommandReadbacks(record_chars=3500)
        result=self.run_request(r);self.assertTrue(result['success'],result)
        page=result['readback']['output'];self.assertTrue(page['shortened_for_readback'])
        self.assertLess(page['end'],512);self.assertEqual(page['requested_end'],512)
        self.assertLessEqual(len(json.dumps(result,ensure_ascii=True)),2476)
        following=self.invoke('READ_DIRECT_OUTPUT',['request-a',page['sha256'],str(page['end']),'100'])
        self.assertTrue(following['success']);self.assertEqual(following['readback']['output']['offset'],page['end'])

    def test_failed_terminal_is_not_reported_as_success(self):
        service=self.select()
        with patch.object(service,'run',return_value=dict(receipt=dict(status='not_dispatched',
                durable_completion=True,delivery_status='completed'),output=None,task_success='unknown')):
            result=self.run_request(self.read_request());self.assertFalse(result['success'])

    def test_no_policy_or_agent_self_selection(self):
        self.select()
        for change in ({'agent_id':'other'},{'binding_revision':2},{'policy':self.b}):
            r=self.read_request();r.update(change)
            self.assertFalse(self.run_request(r)['success'])
        self.assertEqual(list(self.state.iterdir()),[])

    def test_execution_lock_blocks_run_but_not_status(self):
        self.select();self.runtime.require_runtime_setting_unlocked=lambda *a:(_ for _ in ()).throw(ValueError('locked'))
        self.assertFalse(self.run_request(self.read_request())['success'])
        self.assertTrue(self.invoke('SHOW_DIRECT_TOOLS')['success']);self.assertEqual(list(self.state.iterdir()),[])

    def test_create_write_requires_separate_editor_choice(self):
        service=self.select();r=request('write_file');r['payload'].update(path='new.txt',expected_sha256='absent',text='written')
        self.assertFalse(self.run_request(r)['success']);self.assertFalse((self.workspace/'new.txt').exists())
        service.close();self.select(disk_only_writes=True);r['request_id']='write-explicit'
        self.assertTrue(self.run_request(r)['success']);self.assertEqual((self.workspace/'new.txt').read_text(),'written')

    def test_real_process_nonzero_returns_receipt_not_task_success(self):
        self.select();value=self.run_request(self.process_request("import sys;print('out');print('err',file=sys.stderr);sys.exit(3)"))
        self.assertTrue(value['success'],value);self.assertEqual(value['readback']['process_exit_code'],3)
        self.assertEqual(value['readback']['task_success'],'unknown')
        self.assertIn('stdout',self.runtime.DIRECT_TOOLS.output.decode())

    def test_cancel_services_controls_and_withholds_output(self):
        service=self.select();calls=[]
        def control():
            calls.append(True)
            if len(calls)==5:self.domain.cancel('operator stop')
        self.runtime.service_runtime_control_during_model_wait=control
        with self.assertRaises(WorkCancelled):
            with self.domain.scope():self.run_request(self.process_request('import time;time.sleep(3)'))
        self.assertGreaterEqual(len(calls),5);self.assertIsNone(service.output);self.assertTrue(service.close())

    def test_close_from_control_callback_does_not_deliver_late_output(self):
        service=self.select();self.runtime.service_runtime_control_during_model_wait=service.close
        self.assertFalse(self.run_request(self.process_request('import time;time.sleep(.3)'))['success'])
        self.assertIsNone(service.output)

    def test_busy_reentrant_request_cannot_dispatch(self):
        service=self.select();observed=[]
        def control():
            if not observed:observed.append(self.run_request(self.read_request()))
        self.runtime.service_runtime_control_during_model_wait=control
        r=self.process_request('import time;time.sleep(.2)');r['request_id']='process-a'
        self.assertTrue(self.run_request(r)['success']);self.assertFalse(observed[0]['success'])

    def test_duplicate_and_reopened_history_never_restore_output(self):
        service=self.select();r=self.read_request();first=self.run_request(r);self.assertTrue(first['success'])
        duplicate=self.run_request(r);self.assertFalse(duplicate['success']);self.assertIsNone(duplicate['readback']['output'])
        service.close();self.select();again=self.run_request(r)
        self.assertFalse(again['success']);self.assertIsNone(again['readback']['output'])

    def test_lost_ack_remains_uncertain_after_reopen(self):
        service=self.select();service._open();journal=service.owner.direct_routes.journal
        original=journal.record_terminal;r=self.read_request()
        def lost(receipt):original(receipt);raise OSError('ack lost')
        with patch.object(journal,'record_terminal',side_effect=lost):
            result=self.run_request(r);self.assertFalse(result['success']);self.assertIsNone(service.output)
        service.close();self.select();again=self.run_request(r)
        self.assertFalse(again['success']);self.assertTrue(again['readback']['receipt']['duplicate_suppressed'])
        self.assertIsNone(again['readback']['output'])

    def test_controller_pid_and_closed_owner_reject(self):
        service=self.select();r=self.read_request()
        with patch.object(direct.os,'getpid',return_value=service.pid+1):self.assertFalse(self.run_request(r)['success'])
        service.close();self.assertFalse(self.run_request(r)['success'])

    def test_redaction_marks_delivered_text_separately_from_source_handle(self):
        self.select();r=self.read_request(b'PRIVATE text')
        def sanitize(value):
            v=deepcopy(value)
            if v.get('output'):v['output']['text']=v['output']['text'].replace('PRIVATE','[redacted]')
            return v
        self.runtime.sanitize_sensitive_payload=sanitize
        page=self.run_request(r)['readback']['output'];self.assertTrue(page['text_redacted'])
        self.assertEqual(page['sha256'],hashlib.sha256(b'PRIVATE text').hexdigest())
        self.assertEqual(page['delivered_text_sha256'],hashlib.sha256(b'[redacted] text').hexdigest())

    def test_legacy_readback_fallback_does_not_change_settings(self):
        self.runtime.READBACK_SCOPE='legacy';self.invoke('SHOW_DIRECT_TOOLS')
        self.assertEqual(len(self.published),1);self.invoke('SHOW_DIRECT_TOOLS',user=True)
        self.assertEqual(len(self.published),1)

    def test_command_contracts_and_rejections(self):
        for name,args in [('SHOW_DIRECT_TOOLS',[]),('RUN_DIRECT_TOOL',[wire(request()).decode()]),
                          ('READ_DIRECT_OUTPUT',['request-a','a'*64,'0'])]:
            validate_command_arguments(name,args);self.assertTrue(command_failure_stops_batch(name))
            described=describe_command_contract(name)
            self.assertEqual(described['parameter_validation'],'pre_dispatch')
            self.assertEqual(len(described['parameters']),described['max_arguments'])
        for name,args in [('SHOW_DIRECT_TOOLS',['extra']),('RUN_DIRECT_TOOL',['{}']),
                          ('READ_DIRECT_OUTPUT',['x','a'*64,'-1']),('READ_DIRECT_OUTPUT',['x','a'*64,'0','513'])]:
            with self.assertRaises(ValueError):validate_command_arguments(name,args)

    def test_real_ingress_standalone_controller_and_readback_delivery(self):
        from tests.test_aurora_command_ingress import RuntimeIngressTests
        f=RuntimeIngressTests();f.setUp();self.addCleanup(f.doCleanups)
        self.select();r=self.read_request();text='RUN_DIRECT_TOOL('+wire(r).decode()+')'
        for name in direct.COMMANDS:
            f.scope['command_dispatch'][name]=lambda a,u,n=name:self.invoke(n,a,u)
        prepared=f.scope['prepare_command_batch'](text)
        self.assertTrue(f.scope['is_urgent_control_command'](prepared))
        with self.assertRaises(ValueError):f.scope['prepare_command_batch'](text+'; SHOW_DIRECT_TOOLS()')
        with self.assertRaises(ValueError):f.scope['prepare_command_batch'](text,_pending_depth=1)
        f.scope['active_command_queue']=queue.Queue()
        entry=f.scope['enqueue_or_execute_command'](text,False)
        self.assertEqual(entry['submission_status'],'completed',entry)
        self.assertTrue(f.scope['active_command_queue'].empty())
        result=entry['execution_result'];self.assertTrue(result['success'],result);row=result['history_command_results'][0]
        self.assertEqual(row['input'],'RUN_DIRECT_TOOL(<request omitted>)')
        readbacks=CommandReadbacks();receipt=dict(command_batch_id='batch-a',task_id='task-a',inference_request_id='inference-a',is_user=False,
            history_command_results=[row]);self.assertTrue(readbacks.publish(receipt))
        manifest=readbacks.prepare('task-a','next-a');self.assertEqual(len(manifest['records']),1)
        self.assertFalse(manifest['records'][0]['payload_truncated']);readbacks.mark_request('next-a','submitted')
        self.assertEqual(readbacks.prepare('task-a','next-b')['records'],[])

    def test_production_wrappers_startup_and_shutdown_hooks(self):
        tree=ast.parse((ROOT/'aurora2.py').read_text(encoding='utf-8-sig'))
        functions={n.name:n for n in tree.body if isinstance(n,ast.FunctionDef)}
        scope={'sys':SimpleNamespace(modules={'fixture':self.runtime}),'__name__':'fixture'}
        for name in ('show_direct_tools_command','run_direct_tool_command','read_direct_output_command'):
            exec(compile(ast.Module(body=[functions[name]],type_ignores=[]),'production-wrapper','exec'),scope)
        self.assertFalse(scope['show_direct_tools_command']([],False)['readback']['enabled'])
        self.select();self.assertTrue(scope['run_direct_tool_command']([wire(self.read_request()).decode()],False)['success'])
        self.assertIn('selected_runtime',ast.unparse(functions['apply_cli_args']))
        self.assertIn('DIRECT_TOOLS.close()',ast.unparse(functions['main']))
        self.assertIn('--direct-binding',ast.unparse(functions['build_cli_parser']))


if __name__=='__main__':unittest.main()
