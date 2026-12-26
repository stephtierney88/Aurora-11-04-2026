"""Scoped durable admission/recovery; no provider, runtime or transcript imports."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from aurora_chat_catalog import ChatCatalog, ChatCatalogBlocked
from aurora_chat_inputs import ChatInputs, decode_input
from aurora_chat_settings import ChatSettingsPlan
from aurora_control_plane import validate_bridge_request
from aurora_execution_history import canonical
from aurora_input_recovery import InputRecovery

OWNED=[]


def identity(n='one'):return dict(client_id='scoped-test',request_id='request-'+n,message_id='message-'+n)


class ChatInputTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='aurora-chat-input340-');self.base=Path(self.temp.name)
        self.legacy=self.base/'legacy';self.legacy.mkdir();(self.legacy/'keep.txt').write_text('legacy sentinel')
        self.root=self.base/'catalog';self.owners=[];self.children=[];self.addCleanup(self.cleanup)
        self.owner=self.open();self.a=self.owner.create('A',request_id='create-a')['chat']['chat_id']
        self.b=self.owner.create('B',request_id='create-b')['chat']['chat_id']
        self.inputs=self.owner.open_inputs(self.a)

    def open(self):
        owner=ChatCatalog(self.root,legacy_root=self.legacy,allow_settings=True);self.owners.append(owner);return owner

    def cleanup(self):
        for owner in self.owners:owner.close()
        for p in self.children:
            if p.poll() is None:p.terminate();p.communicate(timeout=5)
        self.temp.cleanup();self.assertFalse(self.base.exists())

    def plan(self,chat=None,**kw):return self.owner.settings.plan(chat or self.a,**kw)
    def enqueue(self,text='original text',n='one',channel=None,plan=None):
        channel=channel or self.inputs
        return channel.enqueue(text,identity=identity(n),plan=plan or self.plan(channel.chat_id))['receipt']
    def change(self,values):
        state=self.owner.settings.inspect(self.a)
        return self.owner.settings.save(self.a,values,request_id='settings-'+str(state['revision']),expected_version=state['version'])

    def test_admission_preserves_text_plan_and_legacy_files(self):
        plan=self.plan();text='  Exact text\n猫 🐾  '
        receipt=self.enqueue(text,plan=plan)
        self.assertEqual(receipt['phase'],'queued');self.assertTrue(receipt['in_session_queue'])
        self.assertFalse(receipt['execution_authorized']);self.assertEqual(receipt['plan_sha256'],plan.sha256)
        payload=self.inputs.read(receipt['entry_id'],receipt['version'])
        self.assertEqual(payload['message']['text'],text);self.assertEqual(payload['plan'],plan.to_dict())
        self.assertTrue(validate_bridge_request(payload))  # Intact scoped payload cannot enter the singleton bridge.
        self.assertEqual((self.legacy/'keep.txt').read_text(),'legacy sentinel')
        self.assertEqual(set(p.name for p in self.legacy.iterdir()),{'keep.txt'})

    def test_exact_duplicate_after_settings_change_never_requeues(self):
        plan=self.plan();first=self.enqueue(plan=plan);before=self.inputs.path.read_bytes()
        self.change({'auth.mode':'api_key'})
        duplicate=self.inputs.enqueue('original text',identity=identity(),plan=plan)
        self.assertFalse(duplicate['queued_now']);self.assertTrue(duplicate['duplicate_suppressed'])
        self.assertEqual(duplicate['receipt']['entry_id'],first['entry_id']);self.assertEqual(self.inputs.pending()['total'],1)
        self.assertEqual(before,self.inputs.path.read_bytes())

    def test_changed_text_or_plan_conflicts_and_stale_new_plan_refuses(self):
        plan=self.plan();self.enqueue(plan=plan);before=self.inputs.path.read_bytes()
        with self.assertRaises(ValueError):self.inputs.enqueue('changed',identity=identity(),plan=plan)
        self.change({'auth.mode':'api_key'})
        with self.assertRaises(ValueError):self.inputs.enqueue('original text',identity=identity(),plan=self.plan())
        with self.assertRaises(ValueError):self.inputs.enqueue('new',identity=identity('new'),plan=plan)
        self.assertEqual(before,self.inputs.path.read_bytes());self.assertEqual(self.inputs.pending()['total'],1)

    def test_same_local_ids_are_isolated_by_chat_and_foreign_handles_refuse(self):
        other=self.owner.open_inputs(self.b);a=self.enqueue('A body');b=self.enqueue('B body',channel=other)
        self.assertEqual(a['entry_id'],b['entry_id']);self.assertNotEqual(a['scope'],b['scope'])
        with self.assertRaises(ValueError):self.inputs.cancel(b['entry_id'],b['version'])
        with self.assertRaises(ValueError):other.enqueue('wrong target',identity=identity('x'),plan=self.plan(self.a))
        self.assertEqual(self.inputs.pending()['total'],1);self.assertEqual(other.pending()['total'],1)

    def test_metadata_inspection_is_bounded_and_detached(self):
        for n in range(3):self.enqueue('BODY_SENTINEL',n=str(n))
        result=self.inputs.inspect(limit=1);self.assertEqual(result['total'],3);self.assertEqual(result['omitted_after'],2)
        self.assertNotIn('BODY_SENTINEL',json.dumps(result));self.assertEqual(self.inputs.pending(limit=1)['omitted_after'],2)
        result['entries'][0]['route_intent']['mode']='tampered'
        self.assertEqual(self.inputs.inspect()['entries'][0]['route_intent']['mode'],'openai_chatgpt')
        for kw in ({'offset':-1},{'limit':0},{'offset':True},{'limit':101}):
            with self.assertRaises(ValueError):self.inputs.inspect(**kw)

    def test_exact_versions_required_for_body_and_actions(self):
        row=self.enqueue()
        for version in (None,'','wrong','0'*64):
            with self.assertRaises(ValueError):self.inputs.read(row['entry_id'],version)
            with self.assertRaises(ValueError):self.inputs.cancel(row['entry_id'],version)

    def test_cancel_retry_preserves_frozen_plan_and_appends_session_order(self):
        plan=self.plan();a=self.enqueue('A',n='a',plan=plan);b=self.enqueue('B',n='b')
        cancelled=self.inputs.cancel(a['entry_id'],a['version'])
        self.assertEqual(cancelled['phase'],'cancelled');self.assertEqual(self.inputs.pending()['total'],1)
        self.change({'auth.mode':'api_key'})
        retried=self.inputs.retry(cancelled['entry_id'],cancelled['version'])
        self.assertEqual(retried['phase'],'queued');self.assertEqual(retried['attempt'],2)
        self.assertNotEqual(retried['identity'],a['identity']);self.assertEqual(retried['plan_sha256'],plan.sha256)
        self.assertEqual([r['entry_id'] for r in self.inputs.pending()['entries']],[b['entry_id'],a['entry_id']])
        self.assertEqual(self.inputs.read(retried['entry_id'],retried['version'])['message']['text'],'A')
        with self.assertRaises(ValueError):self.inputs.retry(retried['entry_id'],retried['version'])

    def test_reopen_holds_inputs_and_rejects_old_versions_without_replay(self):
        old=self.enqueue();self.owner.close();self.owner=self.open();self.inputs=self.owner.open_inputs(self.a)
        self.assertEqual(self.inputs.pending()['total'],0)
        row=self.inputs.inspect()['entries'][0];self.assertEqual(row['phase'],'held')
        with self.assertRaises(ValueError):self.inputs.retry(old['entry_id'],old['version'])
        self.assertEqual(self.inputs.retry(row['entry_id'],row['version'])['phase'],'queued')

    def test_wrong_namespace_or_legacy_open_refuses_before_state_transition(self):
        self.enqueue();path=self.inputs.path;self.inputs.close();before=path.read_bytes()
        for kwargs in ({},{'binding_id':'0'*64}):
            with self.assertRaises(ValueError):InputRecovery(path,**kwargs)
            self.assertEqual(path.read_bytes(),before)
        other=self.owner.open_inputs(self.b);other_path=other.path;other.close();other_path.write_bytes(before)
        with self.assertRaises(ValueError):self.owner.open_inputs(self.b)
        self.assertEqual(other_path.read_bytes(),before)

    def test_foreign_payload_refuses_before_queued_becomes_held(self):
        self.enqueue();path=self.inputs.path;self.inputs.close();data=json.loads(path.read_text())
        row=next(iter(data['rows'].values()));payload=json.loads(row['text']);payload['scope']['chat_id']=self.b
        row['text']=canonical(payload).decode();wire=json.dumps(data).encode();path.write_bytes(wire)
        with self.assertRaises(ValueError):self.owner.open_inputs(self.a)
        self.assertEqual(path.read_bytes(),wire)

    def test_bad_plan_and_advanced_route_are_not_silently_admitted(self):
        raw=self.plan().to_dict();raw['execution_authorized']=True
        with self.assertRaises(ValueError):self.enqueue(plan=ChatSettingsPlan(canonical(raw)))
        self.change({'auth.mode':'auto'})
        with self.assertRaises(ValueError):self.enqueue()
        self.assertFalse(self.inputs.path.exists());self.assertEqual(self.inputs.pending()['total'],0)

    def test_invalid_text_identity_and_serialized_capacity_refuse_before_write(self):
        for text in ('','   ','x'*64001,'🐾'*6000):
            with self.assertRaises(ValueError):self.enqueue(text)
        for bad in ({},dict(identity(),request_id=' trims '),dict(identity(),extra='field')):
            with self.assertRaises(ValueError):self.inputs.enqueue('text',identity=bad,plan=self.plan())
        self.assertFalse(self.inputs.path.exists())

    def test_cancel_or_setting_change_in_check_does_not_admit(self):
        def cancel():raise RuntimeError('cancelled')
        with self.assertRaises(RuntimeError):self.inputs.enqueue('text',identity=identity(),plan=self.plan(),check=cancel)
        plan=self.plan()
        with self.assertRaises(ValueError):self.inputs.enqueue('text',identity=identity(),plan=plan,check=lambda:self.change({'auth.mode':'api_key'}))
        self.assertFalse(self.inputs.path.exists())

    def test_close_in_check_prevents_write_and_closes_all_owned_channels(self):
        other=self.owner.open_inputs(self.b)
        with self.assertRaises(ChatCatalogBlocked):self.inputs.enqueue('text',identity=identity(),plan=self.plan(),check=self.owner.close)
        self.assertTrue(self.inputs.closed and other.closed);self.assertFalse(self.inputs.path.exists())

    def test_owner_reuse_and_explicit_child_close(self):
        self.assertIs(self.inputs,self.owner.open_inputs(self.a))
        with self.assertRaises(ChatCatalogBlocked):ChatInputs(self.owner,self.a)
        self.inputs.close();new=self.owner.open_inputs(self.a);self.assertIsNot(new,self.inputs)
        self.owner.close();self.assertTrue(new.closed)

    def test_lost_snapshot_ack_keeps_input_held_after_reopen(self):
        original=self.inputs._recovery._publish
        def lost(*a,**kw):original(*a,**kw);raise OSError('lost snapshot acknowledgement')
        with patch.object(self.inputs._recovery,'_publish',lost):
            with self.assertRaises(OSError):self.enqueue()
        self.assertTrue(self.inputs.faulted)
        self.inputs.close();self.inputs=self.owner.open_inputs(self.a)
        row=self.inputs.inspect()['entries'][0];self.assertEqual(row['phase'],'held');self.assertEqual(self.inputs.pending()['total'],0)
        self.assertFalse(self.inputs.enqueue('original text',identity=identity(),plan=self.plan())['queued_now'])

    def test_new_process_reads_held_scope_and_never_requeues(self):
        import psutil
        self.enqueue();self.owner.close()
        code="""import sys,json
from aurora_chat_catalog import ChatCatalog
with ChatCatalog(sys.argv[1],legacy_root=sys.argv[2],allow_settings=True) as c:
 q=c.open_inputs(sys.argv[3]);print(json.dumps({'pending':q.pending()['total'],'scope':q.scope,'phase':q.inspect()['entries'][0]['phase']}))
"""
        child=subprocess.Popen([sys.executable,'-E','-X','utf8','-c',code,str(self.root),str(self.legacy),self.a],cwd=Path(__file__).resolve().parents[1],stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.children.append(child);evidence=dict(pid=child.pid,created=psutil.Process(child.pid).create_time());OWNED.append(evidence)
        out,err=child.communicate(timeout=8);evidence['exit_code']=child.returncode;self.assertEqual(child.returncode,0,err.decode())
        value=json.loads(out);self.assertEqual(value['pending'],0);self.assertEqual(value['phase'],'held');self.assertEqual(value['scope']['chat_id'],self.a)


class RecoveryBindingTests(unittest.TestCase):
    def test_unbound_snapshot_shape_and_duplicate_behavior_stay_legacy(self):
        with tempfile.TemporaryDirectory(prefix='aurora-binding340-') as folder:
            path=Path(folder)/'input.json';store=InputRecovery(path)
            try:
                self.assertTrue(store.admit('hello',identity()));self.assertFalse(store.admit('hello',identity()))
                self.assertEqual(set(json.loads(path.read_text())),{'schema_version','rows'})
            finally:store.close()

    def test_binding_survives_compaction_without_changing_identity_rules(self):
        with tempfile.TemporaryDirectory(prefix='aurora-binding340-') as folder:
            path=Path(folder)/'input.json';store=InputRecovery(path,binding_id='a'*64)
            try:
                store.admit('hello',identity());row=store.snapshot()['entries'][0]
                store.act(row['entry_id'],row['version'])
                preview=store.compaction_preview(0,1);store.compact(0,1,preview['version'])
                self.assertEqual(json.loads(path.read_text())['binding_id'],'a'*64)
                self.assertFalse(store.admit('hello',identity()))
                with self.assertRaises(ValueError):store.admit('changed',identity())
                raw,document=store._read_current_snapshot();self.assertEqual(document['binding_id'],'a'*64)
            finally:store.close()
            with self.assertRaises(ValueError):InputRecovery(path)

    def test_entry_validator_is_detached_and_runs_before_startup_transition(self):
        with tempfile.TemporaryDirectory(prefix='aurora-binding340-') as folder:
            path=Path(folder)/'input.json';store=InputRecovery(path,binding_id='b'*64)
            store.admit('unchanged',identity());store.close();before=path.read_bytes()
            def reject(row):row['text']='mutated';raise ValueError('bad entry')
            with self.assertRaises(ValueError):InputRecovery(path,binding_id='b'*64,entry_validator=reject)
            self.assertEqual(path.read_bytes(),before)
            def mutate(row):row['text']='detached'
            store=InputRecovery(path,binding_id='b'*64,entry_validator=mutate)
            try:self.assertEqual(store.snapshot()['entries'][0]['text'],'unchanged')
            finally:store.close()

    def test_binding_survives_archive_activation_reopen_and_duplicate_lookup(self):
        with tempfile.TemporaryDirectory(prefix='aurora-binding340-') as folder:
            path=Path(folder)/'input.json'
            store=InputRecovery(path,binding_id='c'*64,allow_archives=True)
            try:
                store.admit('hello',identity());row=store.snapshot()['entries'][0]
                store.act(row['entry_id'],row['version'])
                preview=store.compaction_preview(0,1);store.compact(0,1,preview['version'])
                before=path.read_bytes();preview=store.archive_activation_preview(1)
                result=store.activate_archive(1,preview['version'])
                self.assertEqual(result['target_sha256'],hashlib.sha256(path.read_bytes()).hexdigest())
                original=path.with_name(path.name+'.originals')/result['original']['filename']
                self.assertEqual(original.read_bytes(),before)
                self.assertEqual(json.loads(path.read_text())['binding_id'],'c'*64)
                self.assertFalse(store.admit('hello',identity()))
            finally:store.close()
            before=path.read_bytes()
            with self.assertRaises(ValueError):InputRecovery(path,allow_archives=True)
            with self.assertRaises(ValueError):InputRecovery(path,binding_id='d'*64,allow_archives=True)
            self.assertEqual(path.read_bytes(),before)
            store=InputRecovery(path,binding_id='c'*64,allow_archives=True)
            try:
                self.assertFalse(store.admit('hello',identity()))
                with self.assertRaises(ValueError):store.admit('changed',identity())
            finally:store.close()


if __name__=='__main__':unittest.main()
