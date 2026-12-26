"""DE0 pure contracts + shared journal with synthetic effects; no executor."""
import base64
from copy import deepcopy
from dataclasses import FrozenInstanceError
import hashlib
import json
from pathlib import Path
import tempfile
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import patch

from aurora_control_plane import MutationAdmissionJournal
from aurora_direct_contract import (BINDING_SCHEMA, REQUEST_SCHEMA, CORRELATION,
    DirectOutputBudget, parse_direct_binding, prepare_direct_request)

ROOT = Path(__file__).resolve().parents[1]
OWNED = []


def wire(value):
    return json.dumps(value).encode('utf-8')


def binding():
    return dict(schema=BINDING_SCHEMA, mode='explicit', binding_id='binding-a', revision=1,
        agent_id='agent-a', project_id='project-a', workspace_id='workspace-a',
        environment_id='environment-a', epoch='epoch-a', workspace_root=str(ROOT/'synthetic-workspace'),
        capabilities=['read_file', 'write_file', 'run_process'],
        executables=[dict(id='python', path=str(ROOT/'synthetic-bin'/'python.exe'))],
        environment_keys=['MODE'], limits=dict(max_read_bytes=1024, max_write_bytes=1024,
            max_output_bytes=512, timeout_seconds=5))


def request(op='read_file'):
    b = binding()
    payloads = dict(read_file=dict(path='notes/input.txt', expected_sha256='a'*64, offset=0, limit=128),
        write_file=dict(path='notes/output.txt', expected_sha256='absent', text='synthetic output'),
        run_process=dict(executable_id='python', argv=['script.py', 'literal & text'], cwd='.',
            environment={'MODE': 'fixture'}, stdin_text='', timeout_seconds=2, max_output_bytes=256))
    return dict(schema=REQUEST_SCHEMA, request_id='request-a', job_id='job-a',
        **{k:b[k] for k in CORRELATION}, binding_revision=1, operation=op, payload=payloads[op])


class DirectContractTests(unittest.TestCase):
    def prepare(self, r=None, b=None):
        return prepare_direct_request(wire(r or request()), binding_raw=wire(b or binding()))

    def test_old_runtime_has_no_new_command_or_executor(self):
        source=(ROOT/'aurora2.py').read_text(encoding='utf-8')
        self.assertNotIn('import aurora_direct_contract', source)
        self.assertNotIn('from aurora_direct_contract', source)
        self.assertFalse((ROOT/'synthetic-workspace').exists())
        for op in ('read_file','write_file','run_process'):
            review=self.prepare(request(op)).review()
            for key in ('filesystem_verified','ownership_acquired','dispatched','native_input_fallback'):
                self.assertFalse(review[key])
        self.assertFalse((ROOT/'synthetic-workspace').exists())

    def test_off_and_omitted_mode_are_off(self):
        for mode in ('off', None):
            b=binding()
            if mode is None: b.pop('mode')
            else: b['mode']=mode
            self.assertEqual(parse_direct_binding(wire(b))['mode'],'off')
            with self.assertRaises(ValueError): self.prepare(b=b)

    def test_complete_correlation_and_revision_are_required(self):
        for key in CORRELATION:
            with self.subTest(key=key):
                r=request();r[key]='different'
                with self.assertRaises(ValueError): self.prepare(r)
        for revision in (True,0,2,'1'):
            r=request();r['binding_revision']=revision
            with self.assertRaises(ValueError): self.prepare(r)

    def test_unknown_fields_and_duplicate_json_keys_reject(self):
        for scope in ('request','binding','payload','limits'):
            r=request();b=binding()
            {'request':r,'binding':b,'payload':r['payload'],'limits':b['limits']}[scope]['guess']=1
            with self.assertRaises(ValueError): self.prepare(r,b)
        bad=wire(request()).replace(b'"schema":',b'"schema":"duplicate","schema":',1)
        with self.assertRaises(ValueError): prepare_direct_request(bad,binding_raw=wire(binding()))

    def test_capabilities_and_executable_alias_are_explicit(self):
        b=binding();b['capabilities']=['read_file']
        with self.assertRaises(ValueError): self.prepare(request('run_process'),b)
        b=binding();b['executables']=[]
        with self.assertRaises(ValueError): self.prepare(request('run_process'),b)
        r=request('run_process');r['payload']['executable_id']='unknown'
        with self.assertRaises(ValueError): self.prepare(r)
        for values in (['read_file','read_file'], ['shell'], [None]):
            b=binding();b['capabilities']=values
            with self.assertRaises(ValueError): self.prepare(b=b)

    def test_invalid_binding_roots_and_executable_paths_reject(self):
        for path in ('relative','C:/','//server/share/path','C:/safe/../elsewhere','C:/safe/link:stream'):
            b=binding();b['workspace_root']=path
            with self.assertRaises(ValueError): self.prepare(b=b)
        b=binding();b['executables'][0]['path']='python.exe'
        with self.assertRaises(ValueError): self.prepare(request('run_process'),b)

    def test_path_traversal_device_stream_and_ambiguous_names_reject(self):
        paths=['../other','dir/../other','C:/other','C:relative','/absolute','\\rooted',
               '//host/share','a//b','a\\\\b','.', './a','a/', 'a:stream','CON.txt',
               'dir/LPT1', 'file.', 'file ', 'SHORT~1/a', 'wild*', 'wild?', 'nul\0file']
        for path in paths:
            with self.subTest(path=path):
                r=request();r['payload']['path']=path
                with self.assertRaises(ValueError): self.prepare(r)
        r=request();r['payload']['path']='sub folder/日本語.txt'
        self.assertIn('日本語.txt',self.prepare(r).review()['target'])

    def test_process_cwd_is_workspace_relative_and_arguments_literal(self):
        r=request('run_process');r['payload']['argv']=['', 'a b', '$(not_executed)', 'x;y', 'quoted"value']
        plan=self.prepare(r);self.assertEqual(json.loads(plan.wire)['request']['payload']['argv'],r['payload']['argv'])
        for cwd in ('../sibling',str(ROOT),'C:/outside'):
            r['payload']['cwd']=cwd
            with self.assertRaises(ValueError): self.prepare(r)

    def test_file_revisions_ranges_and_utf8_limits(self):
        for digest in (None,'current','A'*64,'absent'):
            r=request();r['payload']['expected_sha256']=digest
            with self.assertRaises(ValueError): self.prepare(r)
        r=request('write_file');r['payload']['expected_sha256']='a'*64
        self.prepare(r)
        r['payload']['text']='é'*513
        with self.assertRaises(ValueError): self.prepare(r)
        r['payload']['text']='';self.prepare(r)
        for key,val in [('offset',-1),('offset',True),('limit',0),('limit',1025)]:
            r=request();r['payload'][key]=val
            with self.assertRaises(ValueError): self.prepare(r)

    def test_process_limits_environment_no_implicit_inheritance(self):
        for key,val in [('timeout_seconds',6),('timeout_seconds',True),('timeout_seconds',float('nan')),
                        ('timeout_seconds',10**1000),
                        ('max_output_bytes',513),('max_output_bytes',False),('argv','python script.py'),
                        ('argv',['x\0y']),('argv',['x']*65),('stdin_text','x'*8193)]:
            with self.subTest(key=key,val=str(val)[:20]):
                r=request('run_process');r['payload'][key]=val
                with self.assertRaises(ValueError): self.prepare(r)
        for env in ({'UNDECLARED':'x'},{'MODE':'x','mode':'y'}):
            r=request('run_process');r['payload']['environment']=env
            with self.assertRaises(ValueError): self.prepare(r)
        r=request('run_process');r['payload']['environment']={'mode':'x'}
        self.assertEqual(json.loads(self.prepare(r).wire)['request']['payload']['environment'],{'MODE':'x'})

    def test_immutable_intent_and_metadata_do_not_leak_body_fields(self):
        r=request('run_process');r['payload']['stdin_text']='secret-fixture-stdin'
        r['payload']['argv']=['secret-fixture-argument'];r['payload']['environment']={'MODE':'secret-fixture-value'}
        plan=self.prepare(r);frozen=plan.wire
        r['payload']['argv'][0]='changed'
        self.assertEqual(plan.wire,frozen)
        with self.assertRaises(FrozenInstanceError): plan.wire=b'changed'
        self.assertNotIn('secret-fixture',json.dumps(plan.review()))
        view=plan.review();view['correlation']['agent_id']='changed'
        self.assertEqual(plan.review()['correlation']['agent_id'],'agent-a')

    def test_policy_changes_change_shared_admission_identity(self):
        plan=self.prepare(request('run_process'))
        for key in ('revision','workspace_root','executables','limits'):
            b=binding();r=request('run_process')
            if key=='revision': b[key]=2;r['binding_revision']=2
            if key=='workspace_root': b[key]=str(ROOT/'other-synthetic')
            if key=='executables': b[key][0]['path']=str(ROOT/'synthetic-bin'/'other.exe')
            if key=='limits': b[key]['timeout_seconds']=4
            self.assertNotEqual(self.prepare(r,b).admission_text(),plan.admission_text())

    def test_output_aggregate_bound_digest_and_unknown_coverage(self):
        output=DirectOutputBudget(5)
        output.feed('stdout',b'abcd');output.feed('stderr',b'xyz');output.feed('stdout',b'ef')
        report=output.snapshot();out,err=report['streams']['stdout'],report['streams']['stderr']
        self.assertEqual(base64.b64decode(out['prefix_base64']),b'abcd')
        self.assertEqual(base64.b64decode(err['prefix_base64']),b'x')
        self.assertEqual(out['observed_sha256'],hashlib.sha256(b'abcdef').hexdigest())
        self.assertEqual(sum(x['retained_bytes'] for x in report['streams'].values()),5)
        self.assertEqual(sum(x['omitted_bytes'] for x in report['streams'].values()),4)
        self.assertFalse(report['complete'])
        report['streams']['stdout']['observed_bytes']=999
        self.assertEqual(output.snapshot()['streams']['stdout']['observed_bytes'],6)

    def test_invalid_output_feed_does_not_change_evidence(self):
        output=DirectOutputBudget(8);before=output.snapshot()
        with self.assertRaises(AttributeError): output.limit=999
        for stream,chunk in [('other',b'x'),('stdout','text'),('stderr',b'x'*65537)]:
            with self.assertRaises(ValueError): output.feed(stream,chunk)
            self.assertEqual(output.snapshot(),before)
        for limit in (True,0,1048577):
            with self.assertRaises(ValueError): DirectOutputBudget(limit)

    def test_preparation_performs_no_io_or_process_launch(self):
        r=wire(request('run_process'));b=wire(binding())
        with (patch('builtins.open',side_effect=AssertionError('Unexpected file read')),
             patch('pathlib.Path.open',side_effect=AssertionError('Unexpected path read')),
             patch('subprocess.Popen',side_effect=AssertionError('Unexpected process'))):
            self.assertFalse(prepare_direct_request(r,binding_raw=b).review()['dispatched'])

    def test_concurrent_streams_share_one_output_cap(self):
        output=DirectOutputBudget(127)
        def emit(stream):
            for _ in range(100): output.feed(stream,b'1234')
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs=[pool.submit(emit,name) for name in ('stdout','stderr')]
            for job in jobs: job.result(timeout=5)
        rows=output.snapshot()['streams'].values()
        self.assertEqual(sum(row['retained_bytes'] for row in rows),127)
        self.assertEqual(sum(row['observed_bytes'] for row in rows),800)

    def test_binary_and_split_unicode_output_preserve_exact_bytes(self):
        output=DirectOutputBudget(3);output.feed('stdout',b'\xff\xf0\x9f\x98\x80')
        row=output.snapshot()['streams']['stdout']
        self.assertEqual(base64.b64decode(row['prefix_base64']),b'\xff\xf0\x9f')
        self.assertEqual(row['omitted_bytes'],2)

    def test_shared_journal_duplicate_conflict_restart_and_uncertain_effect(self):
        """Synthetic adapter effects only; no new admission or retry implementation."""
        with tempfile.TemporaryDirectory(prefix='aurora-direct-contract-264-') as directory:
            root=Path(directory);plan=self.prepare(request('write_file'))
            journal=MutationAdmissionJournal(root,session_id='fixture264')
            client='aurora-direct-contract-fixture-v1';effects=[]
            def reserve(p):
                return journal.reserve(p.admission_text(),client_id=client,request_id='request-a',
                    message_id='job-a',command_name='DIRECT_CONTRACT_FIXTURE')
            admitted=reserve(plan);self.assertEqual(admitted['decision'],'admitted')
            effects.append('synthetic write')
            self.assertEqual(reserve(plan)['decision'],'duplicate_uncertain')
            journal=MutationAdmissionJournal(root,session_id='restart264')
            self.assertEqual(reserve(plan)['decision'],'duplicate_uncertain')
            changed=request('write_file');changed['payload']['text']='changed'
            self.assertEqual(reserve(self.prepare(changed))['decision'],'request_conflict')
            receipt=dict(client_id=client,request_id='request-a',mutation_admission_id=admitted['admission_id'],
                command_digest=admitted['command_digest'],terminal=True,status='synthetic_applied')
            self.assertTrue(journal.record_terminal(receipt))
            self.assertEqual(reserve(plan)['decision'],'duplicate_terminal')
            journal=MutationAdmissionJournal(root,session_id='restart264b')
            self.assertEqual(reserve(plan)['decision'],'duplicate_terminal')
            self.assertEqual(effects,['synthetic write'])
            self.assertNotIn('synthetic output',journal.paths['mutation_log'].read_text())
        self.assertFalse(root.exists());OWNED.append(dict(path=str(root),removed=True))


if __name__ == '__main__':
    unittest.main()
