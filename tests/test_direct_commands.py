"""Explicit operator entry over fixed owned files and Python; no live services."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from aurora_cli import main, complete_shell_line, execute_shell_line, shell_history_is_sensitive
from aurora_control_plane import MutationAdmissionJournal, control_plane_paths
from aurora_direct_commands import (DirectCommands, preview_direct_command,
    inspect_direct_history, delivery_view, _interrupt_signal)
from aurora_worker_admission_owner import WorkerAdmissionOwner
from tests.test_direct_contract import binding, request, wire
from tests.test_direct_process_lifecycle import open_exact
from tests.direct_process_lifecycle_fixture import identity

OWNED=[]
PROCESSES=[]


@unittest.skipUnless(os.name=='nt','Windows direct operator route')
class DirectCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='aurora-direct-cli-271-')
        self.root=Path(self.temp.name);OWNED.append(str(self.root))
        self.workspace=self.root/'workspace';self.workspace.mkdir()
        self.state=self.root/'admission';self.runtime=self.root/'runtime'
        self.b=binding();self.b.update(workspace_root=str(self.workspace),executables=[dict(id='python',path=sys.executable)])
        self.binding_file=self.root/'binding.json';self.request_file=self.root/'request.json'
        self.binding_file.write_bytes(wire(self.b));self.owners=[]
        self.addCleanup(self.cleanup)

    def cleanup(self):
        import _winapi
        for owner in self.owners:self.assertTrue(owner.close())
        path=control_plane_paths(self.state)['mutation_log']
        if path.exists():
            for line in path.read_text().splitlines():
                row=json.loads(line)
                if row.get('event')=='mutation_progress' and row['progress']['progress_id']=='direct_process_registered':
                    record=row['progress']['payload']['process'];PROCESSES.append(record)
        for record in PROCESSES:
            handle=open_exact(record)
            if handle is not None:
                try:self.assertEqual(_winapi.WaitForSingleObject(handle,3000),0)
                finally:_winapi.CloseHandle(handle)
        self.temp.cleanup();self.assertFalse(self.root.exists())

    def read_request(self, content=b'fixture selected text'):
        (self.workspace/'in.txt').write_bytes(content)
        r=request();r['payload'].update(path='in.txt',expected_sha256=hashlib.sha256(content).hexdigest())
        self.request_file.write_bytes(wire(r));return r

    def process_request(self, code="print('fixed result')"):
        r=request('run_process');r['payload'].update(argv=['-I','-S','-c',code],environment={},timeout_seconds=4)
        self.request_file.write_bytes(wire(r));return r

    def invoke(self, action, *extra):
        args=['--root',str(self.runtime),'direct',action]
        if action=='inspect':args+=['--state-root',str(self.state),'--request-id','request-a']
        else:
            args+=['--binding',str(self.binding_file)]
            if action!='policy':args+=['--request',str(self.request_file)]
            if action=='run':args+=['--state-root',str(self.state)]
        args+=list(extra)
        out=io.StringIO()
        with contextlib.redirect_stdout(out):code=main(args)
        return code,json.loads(out.getvalue())

    def owner_commands(self, **kw):
        owner=WorkerAdmissionOwner(self.state,allow_direct=True);self.owners.append(owner)
        commands=DirectCommands(owner,**kw)
        selection=commands.select_binding(wire(self.b),expected_revision=0)
        return owner,commands,selection

    def test_policy_and_preview_are_inert_and_redact_request_content(self):
        self.process_request("print('PRIVATE_BODY_SENTINEL')")
        for action in ('policy','preview'):
            code,value=self.invoke(action)
            self.assertEqual(code,0);self.assertFalse(value['dispatched'])
            self.assertFalse(self.state.exists());self.assertFalse(self.runtime.exists())
            self.assertNotIn('PRIVATE_BODY_SENTINEL',json.dumps(value))
        value=self.invoke('preview')[1]
        self.assertEqual(value['policy']['executables'][0]['path'],str(Path(sys.executable)).lower())
        self.assertEqual(value['editor_policy'],'unknown')

    def test_exact_read_and_restart_duplicate_then_inspection_without_output(self):
        self.read_request()
        digest=self.invoke('preview')[1]['review_sha256']
        code,value=self.invoke('run','--expected-review',digest)
        self.assertEqual(code,0);self.assertEqual(value['output']['text'],'fixture selected text')
        code,duplicate=self.invoke('run','--expected-review',digest)
        self.assertEqual(code,3);self.assertIsNone(duplicate['output'])
        self.assertTrue(duplicate['receipt']['duplicate_suppressed'])
        before={p.name:p.read_bytes() for p in self.state.iterdir() if p.is_file()}
        code,seen=self.invoke('inspect')
        self.assertEqual(code,0);self.assertTrue(seen['observation_is_historical'])
        self.assertEqual(len(seen['record']['progress']),2)
        self.assertNotIn('fixture selected text',json.dumps(seen))
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.state.iterdir() if p.is_file()})

    def test_changed_preview_request_or_binding_rejected_before_owner(self):
        self.read_request();digest=self.invoke('preview')[1]['review_sha256']
        for variant in ('request','binding','editor'):
            with self.subTest(variant=variant):
                self.read_request();self.binding_file.write_bytes(wire(self.b))
                flags=[]
                if variant=='request':
                    r=json.loads(self.request_file.read_bytes());r['payload']['limit']=10;self.request_file.write_bytes(wire(r))
                elif variant=='binding':
                    b=dict(self.b);b['capabilities']=['read_file'];self.binding_file.write_bytes(wire(b))
                else:flags=['--disk-only-writes']
                code,value=self.invoke('run','--expected-review',digest,*flags)
                self.assertEqual(code,2);self.assertEqual(value['stage'],'compare_review');self.assertFalse(self.state.exists())

    def test_same_request_id_changed_payload_conflicts_after_new_review(self):
        self.read_request();digest=self.invoke('preview')[1]['review_sha256']
        self.assertEqual(self.invoke('run','--expected-review',digest)[0],0)
        r=json.loads(self.request_file.read_bytes());r['payload']['limit']=5;self.request_file.write_bytes(wire(r))
        digest=self.invoke('preview')[1]['review_sha256']
        code,value=self.invoke('run','--expected-review',digest)
        self.assertEqual(code,3);self.assertIsNone(value['output'])
        self.assertEqual(value['receipt']['admission_status'],'request_conflict')

    def test_create_write_requires_explicit_matching_editor_choice(self):
        r=request('write_file');r['payload'].update(path='created.txt',text='created fixture')
        self.request_file.write_bytes(wire(r))
        digest=self.invoke('preview')[1]['review_sha256']
        self.assertEqual(self.invoke('run','--expected-review',digest)[0],3)
        self.assertFalse((self.workspace/'created.txt').exists())
        r['request_id']='write-explicit';self.request_file.write_bytes(wire(r))
        digest=self.invoke('preview','--disk-only-writes')[1]['review_sha256']
        self.assertEqual(self.invoke('run','--expected-review',digest,'--disk-only-writes')[0],0)
        self.assertEqual((self.workspace/'created.txt').read_text(),'created fixture')

    def test_process_output_and_exit_status_are_not_task_success(self):
        for status in (0,7):
            r=self.process_request(f"print('fixed result');raise SystemExit({status})")
            r['request_id']=f'process-{status}';self.request_file.write_bytes(wire(r))
            digest=self.invoke('preview')[1]['review_sha256']
            code,value=self.invoke('run','--expected-review',digest)
            self.assertEqual(code,0 if status==0 else 4)
            self.assertEqual(value['receipt']['status'],'process_exited')
            self.assertIsNone(value['receipt']['task_success'])
            self.assertIsNotNone(value['output'])

    def test_explicit_replacement_retains_original_and_records_editor_choice(self):
        self.b['file_write_mode']='in_place_with_backup';self.binding_file.write_bytes(wire(self.b))
        target=self.workspace/'old.txt';target.write_bytes(b'original fixture')
        r=request('write_file');r['payload'].update(path='old.txt',text='new fixture',
            expected_sha256=hashlib.sha256(target.read_bytes()).hexdigest())
        self.request_file.write_bytes(wire(r))
        digest=self.invoke('preview','--disk-only-writes')[1]['review_sha256']
        self.assertEqual(self.invoke('run','--expected-review',digest,'--disk-only-writes')[0],0)
        record=self.invoke('inspect')[1]['record']
        observation=record['progress'][-1]['payload']['observation']
        self.assertEqual(observation['editor_state'],'disk_only_authorized')
        self.assertEqual(Path(observation['backup']['path']).read_bytes(),b'original fixture')
        self.assertEqual(target.read_bytes(),b'new fixture')

    def test_busy_owner_prevents_run_and_history_reader(self):
        self.read_request();digest=self.invoke('preview')[1]['review_sha256']
        owner=WorkerAdmissionOwner(self.state,allow_direct=True);self.owners.append(owner)
        code,value=self.invoke('run','--expected-review',digest)
        self.assertEqual(code,2);self.assertEqual(value['stage'],'acquire_owner')
        self.assertEqual(self.invoke('inspect')[0],2)
        self.assertEqual(owner.summary()['journal']['reserved_count'],0)

    def test_inspection_missing_root_and_absent_id_do_not_create(self):
        self.assertEqual(self.invoke('inspect')[0],2);self.assertFalse(self.state.exists())
        owner=WorkerAdmissionOwner(self.state,allow_direct=True);owner.close()
        before={p.name:p.read_bytes() for p in self.state.iterdir()}
        self.assertEqual(self.invoke('inspect')[0],1)
        self.assertEqual(before,{p.name:p.read_bytes() for p in self.state.iterdir()})

    def test_lost_terminal_ack_withholds_then_inspection_preserves_history(self):
        self.read_request();digest=self.invoke('preview')[1]['review_sha256']
        original=MutationAdmissionJournal.record_terminal
        def lost(journal,receipt):
            original(journal,receipt);raise OSError('PRIVATE_EXCEPTION_SENTINEL')
        with patch.object(MutationAdmissionJournal,'record_terminal',lost):
            code,value=self.invoke('run','--expected-review',digest)
        self.assertEqual(code,3);self.assertIsNone(value['output'])
        self.assertNotIn('PRIVATE_EXCEPTION_SENTINEL',json.dumps(value))
        self.assertIsNotNone(self.invoke('inspect')[1]['record']['terminal_receipt'])
        self.assertTrue(self.invoke('run','--expected-review',digest)[1]['receipt']['duplicate_suppressed'])

    def test_binding_selection_and_detached_readback_preserve_cas(self):
        self.read_request();owner,commands,selection=self.owner_commands()
        self.assertIsNone(selection['before']);self.assertFalse(selection['persistent'])
        selection['after']['capabilities'].clear()
        self.assertTrue(commands.routes.binding('agent-a')['capabilities'])
        b=dict(self.b);b.update(mode='off',revision=2)
        changed=commands.select_binding(wire(b),expected_revision=1)
        self.assertEqual(changed['before']['revision'],1);self.assertEqual(changed['after']['mode'],'off')
        with self.assertRaises(ValueError):commands.preview(self.request_file.read_bytes())
        with self.assertRaises(ValueError):commands.select_binding(wire(b),expected_revision=1)
        self.assertEqual(owner.summary()['journal']['reserved_count'],0)

    def test_session_preview_never_authorizes_new_revision(self):
        self.read_request();owner,commands,_=self.owner_commands()
        raw=self.request_file.read_bytes();digest=commands.preview(raw)['review_sha256']
        b=dict(self.b);b['revision']=2;commands.select_binding(wire(b),expected_revision=1)
        with self.assertRaises(ValueError):commands.execute(raw,expected_review=digest)
        self.assertEqual(owner.summary()['journal']['reserved_count'],0)

    def test_session_requires_explicit_owner_and_valid_ids(self):
        with WorkerAdmissionOwner(self.root/'legacy') as owner:
            with self.assertRaises(RuntimeError):DirectCommands(owner)
        with self.assertRaises(TypeError):DirectCommands(object())
        _,commands,_=self.owner_commands()
        for value in ('invalid id','',None):
            with self.assertRaises(ValueError):commands.inspect(value)
            with self.assertRaises(ValueError):commands.cancel(value)
        self.assertFalse(commands.cancel('agent-a')['cancellation_requested'])

    def test_ctrl_c_handler_requests_cancel_and_restores_handler(self):
        import threading
        old=signal.getsignal(signal.SIGINT);event=threading.Event()
        with self.assertRaises(RuntimeError):
            with _interrupt_signal(event):
                signal.getsignal(signal.SIGINT)(signal.SIGINT,None)
                self.assertTrue(event.is_set());raise RuntimeError('exit fixture')
        self.assertIs(signal.getsignal(signal.SIGINT),old)

    def test_cancellation_from_cli_signal_withholds_output_and_releases_owner(self):
        from aurora_direct_files import read_direct_file
        self.read_request();digest=self.invoke('preview')[1]['review_sha256']
        def cancelled(*a,**kw):
            result=read_direct_file(*a,**kw)
            signal.getsignal(signal.SIGINT)(signal.SIGINT,None)
            return result
        with patch('aurora_direct_routes.read_direct_file',cancelled):
            code,value=self.invoke('run','--expected-review',digest)
        self.assertEqual(code,3);self.assertIsNone(value['output'])
        self.assertEqual(self.invoke('inspect')[0],0)

    def test_malformed_oversized_and_body_errors_do_not_echo_or_activate(self):
        self.read_request()
        for raw in (b'{PRIVATE_JSON_SENTINEL',b'x'*65537,b'{}'):
            self.request_file.write_bytes(raw)
            code,value=self.invoke('preview')
            self.assertEqual(code,2);self.assertNotIn('PRIVATE_JSON_SENTINEL',json.dumps(value))
            self.assertFalse(self.state.exists())

    def test_runtime_root_and_unrestored_binding_revision_rejected(self):
        self.read_request();digest=self.invoke('preview')[1]['review_sha256']
        code,value=self.invoke('run','--expected-review',digest,'--state-root',str(self.runtime))
        self.assertEqual(code,2);self.assertEqual(value['stage'],'select_state_root')
        self.assertFalse(self.runtime.exists())
        self.b['revision']=2;self.binding_file.write_bytes(wire(self.b))
        r=json.loads(self.request_file.read_bytes());r['binding_revision']=2;self.request_file.write_bytes(wire(r))
        digest=self.invoke('preview')[1]['review_sha256']
        self.assertEqual(self.invoke('run','--expected-review',digest)[0],2)
        self.assertFalse(self.state.exists())

    def test_binary_delivery_and_non_deliverable_bytes(self):
        self.read_request(b'\xff\x00\x01');digest=self.invoke('preview')[1]['review_sha256']
        code,value=self.invoke('run','--expected-review',digest)
        self.assertEqual(code,0);self.assertEqual(value['output']['encoding'],'base64')
        with self.assertRaises(ValueError):delivery_view(dict(output=b'x',receipt={}))

    def test_shell_discovery_and_no_direct_history(self):
        self.read_request()
        values=complete_shell_line('direct ',root=self.root,catalog=[])['candidates']
        self.assertEqual(set(values),{'policy','preview','run','inspect'})
        self.assertTrue(shell_history_is_sensitive('direct run --binding something'))
        out=io.StringIO()
        with contextlib.redirect_stdout(out):
            code=execute_shell_line(f'direct preview --binding "{self.binding_file}" --request "{self.request_file}"',root=self.runtime,catalog=[])
        self.assertEqual(code,0);self.assertFalse(self.state.exists())

    def test_fresh_cli_process_uses_existing_evidence_without_reexecution(self):
        self.read_request();digest=self.invoke('preview')[1]['review_sha256']
        self.assertEqual(self.invoke('run','--expected-review',digest)[0],0)
        command=[sys.executable,'-I',str(Path(__file__).resolve().parents[1]/'aurora_cli.py'),
                 '--root',str(self.runtime),'direct','inspect','--state-root',str(self.state),'--request-id','request-a']
        # -I removes script-dir imports; use an explicit isolated bootstrap instead.
        bootstrap='import sys;sys.path.insert(0,sys.argv.pop(1));from aurora_cli import main;raise SystemExit(main(sys.argv[1:]))'
        command=[sys.executable,'-I','-c',bootstrap,str(Path(__file__).resolve().parents[1]),*command[3:]]
        child=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                               creationflags=subprocess.CREATE_NO_WINDOW,env={'SYSTEMROOT':os.environ['SYSTEMROOT']})
        PROCESSES.append(identity(child._handle,child.pid))
        try:
            stdout,stderr=child.communicate(timeout=10)
            self.assertEqual(child.returncode,0,stderr.decode(errors='replace'))
            self.assertTrue(json.loads(stdout)['observation_is_historical'])
        finally:
            if child.poll() is None:child.kill();child.wait(timeout=5)
            child.stdout.close();child.stderr.close()
