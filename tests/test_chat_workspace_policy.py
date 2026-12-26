"""WB0 declarations/admission only; native/provider/direct execution is forbidden."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import aurora_chat_workspace_policy as policy
from aurora_chat_catalog import ChatCatalog, ChatCatalogBlocked
from aurora_chat_inputs import decode_input
from aurora_chat_reader_policy import history_reader_policy, reader_task
from aurora_chat_runtime import prepare_plan
from aurora_control_plane import MutationAdmissionJournal
from aurora_execution_history import canonical
from tests import test_chat_runtime as fixtures
from tests import test_chat_composer_panel as panel_fixtures
from tests.test_direct_contract import binding

SCOPE=dict(catalog_id='a'*32,chat_id='chat-'+'b'*32)
IDENTITY=dict(client_id='workspace362',request_id='input-one',message_id='input-one')
REFERENCE=dict(event_id='h-'+'c'*64,event_hash='d'*64)


def selected(scope=None, **changes):
    b=binding();root=Path(b['workspace_root']).parent
    args=dict(revision=1,controller_session='session-a',direct_service_id='service-a',direct_binding=b,
        workspace_identity=dict(volume_serial=1,file_id=2),receipt_root=str(root/'synthetic-receipts'),
        receipt_identity=dict(volume_serial=1,file_id=3),
        sources=[dict(source_id='source-a',label='Selected notes',path='notes/input.txt',expected_sha256='a'*64,source_bytes=500)],
        policy=policy.workspace_policy(limits={'excerpt_bytes':128,'deadline_seconds':5}))
    args.update(changes);return policy.workspace_selection(scope or SCOPE,**args)


def task_attempt(selection=None, identity=None, attempt=1, epoch='e'*32):
    selection=selection or selected();identity=identity or IDENTITY
    task=policy.workspace_task(selection['scope'],identity,selection)
    value=dict(workspace_task=task,message=dict(identity=identity),plan=dict(effective={'model.transport':{'value':'chat_completions'}}))
    row=dict(original_identity=identity,identity=identity if attempt==1 else dict(identity,request_id='retry',message_id='retry'),attempt=attempt)
    return task,policy.workspace_attempt(selection['scope'],value,row,epoch)


def intent(task=None,attempt=None,**changes):
    if task is None:task,attempt=task_attempt()
    args=dict(response_reference=REFERENCE,call_id='read-one',source_id='source-a',offset=0,limit=32);args.update(changes)
    return policy.prepare_workspace_read(task,attempt,**args)


class WorkspaceContractTests(unittest.TestCase):
    def test_caps_and_profile_are_closed_lower_only(self):
        self.assertEqual(policy.workspace_policy()['limits'],policy.LIMITS)
        for key,maximum in policy.LIMITS.items():
            self.assertEqual(policy.workspace_policy(limits={key:1})['limits'][key],1)
            for bad in (0,-1,True,1.5,'1',None,maximum+1):
                with self.subTest(key=key,bad=bad),self.assertRaises(ValueError):policy.workspace_policy(limits={key:bad})
        p=policy.workspace_policy()
        for bad in (dict(p,extra=True),dict(p,profile='all'),dict(p,operations=['run_process']),dict(p,limits={})):
            with self.assertRaises(ValueError):policy.checked_workspace_policy(bad)

    def test_parse_freeze_and_prepare_do_not_open_disk_or_dispatch(self):
        with (patch('builtins.open',side_effect=AssertionError('disk access')),patch('os.stat',side_effect=AssertionError('stat')),
                patch('aurora_direct_routes.DirectRoutes.submit',side_effect=AssertionError('direct dispatch'))):
            s=selected();task,attempt=task_attempt(s);view=intent(task,attempt).review()
        self.assertEqual(s['verification'],'declared_unverified');self.assertFalse(s['ownership_acquired']);self.assertFalse(s['execution_authorized'])
        self.assertFalse(view['filesystem_verified']);self.assertFalse(view['dispatched']);self.assertLessEqual(len(view['request_id']),100)

    def test_manifest_detaches_normalizes_and_rejects_aliases(self):
        source=selected()['manifest']['entries'][0];source['path']='notes\\input.txt'
        m=policy.workspace_manifest([source]);source['label']='mutated'
        self.assertEqual(m['entries'][0]['path'],'notes/input.txt');self.assertEqual(m['entries'][0]['label'],'Selected notes')
        for second in (dict(m['entries'][0],source_id='other',path='NOTES/Input.txt'),dict(m['entries'][0],path='other.txt')):
            with self.assertRaises(ValueError):policy.workspace_manifest([m['entries'][0],second])

    def test_manifest_rejects_unsafe_paths_invalid_utf8_and_extra_authority(self):
        source=selected()['manifest']['entries'][0]
        for path in ('../outside','C:/outside','file:stream','NUL','a//b','a~1/b','a/./b','a.','a\x00b','a\ud800'):
            with self.subTest(path=repr(path)),self.assertRaises((ValueError,UnicodeError)):policy.workspace_manifest([dict(source,path=path)])
        for source in (dict(source,label='\ud800'),dict(source,source_bytes=True),dict(source,expected_sha256='absent'),dict(source,permission=True)):
            with self.assertRaises(ValueError):policy.workspace_manifest([source])

    def test_manifest_count_size_and_byte_reservations(self):
        source=selected()['manifest']['entries'][0]
        for sources in ([],[dict(source,source_id=str(i),path=f'{i}.txt') for i in range(17)], [dict(source,source_bytes=policy.MAX_SOURCE_BYTES+1)]):
            with self.assertRaises(ValueError):policy.workspace_manifest(sources)
        many=[dict(source,source_id=str(i),path=str(i)+'x'*1016,label='y'*160) for i in range(16)]
        b=binding();b['executables']=[dict(id='exec'+str(i),path=str(Path(b['workspace_root']).parent/(str(i)+'x'*900))) for i in range(16)]
        with self.assertRaisesRegex(ValueError,'byte bound'):selected(sources=many,direct_binding=b)

    def test_selection_respects_direct_scope_and_declared_node_identity(self):
        b=binding()
        for change in ({'mode':'off'},{'capabilities':['write_file']}):
            with self.assertRaises(ValueError):selected(direct_binding=dict(b,**change))
        with self.assertRaises(ValueError):selected(policy=policy.workspace_policy())
        for root in (b['workspace_root'],str(Path(b['workspace_root'])/'receipts'),str(Path(b['workspace_root']).parent)):
            with self.assertRaises(ValueError):selected(receipt_root=root)
        for bad in ({'volume_serial':True,'file_id':2},{'volume_serial':1,'file_id':0},{'volume_serial':1,'file_id':2,'verified':True}):
            with self.assertRaises(ValueError):selected(workspace_identity=bad)

    def test_selection_digest_scope_and_verification_flags_are_exact(self):
        s=selected()
        for field,value in [('revision',True),('execution_authorized',True),('ownership_acquired',True),('verification','verified'),('direct_binding_sha256','0'*64)]:
            with self.assertRaises(ValueError):policy.checked_workspace_selection(dict(s,**{field:value}),SCOPE)
        for field in ('version','schema'):
            bad=deepcopy(s);bad['manifest'][field]='changed'
            with self.assertRaises(ValueError):policy.checked_workspace_selection(bad,SCOPE)
        with self.assertRaises(ValueError):policy.checked_workspace_selection(s,dict(SCOPE,chat_id='chat-'+'f'*32))
        self.assertEqual(policy.checked_workspace_selection(s,SCOPE),s)

    def test_ids_are_stable_across_owner_epoch_and_mutable_provenance(self):
        task,attempt=task_attempt();base=json.loads(intent(task,attempt).wire)
        epoch=dict(attempt,owner_epoch='f'*32)
        self.assertEqual(intent(task,epoch).wire,intent(task,attempt).wire)
        for next_intent in (intent(task,attempt,offset=1),intent(task,attempt,response_reference=dict(REFERENCE,event_hash='e'*64)),
                intent(*task_attempt(selected(revision=2,direct_service_id='service-b')))):
            other=json.loads(next_intent.wire)
            self.assertEqual(base['request']['request_id'],other['request']['request_id'])
            self.assertNotEqual(base,other)

    def test_ids_separate_chat_input_attempt_and_call(self):
        variants=[intent(),intent(call_id='read-two'),intent(*task_attempt(identity=dict(IDENTITY,request_id='two'))),
                  intent(*task_attempt(attempt=2)),intent(*task_attempt(selected(dict(SCOPE,chat_id='chat-'+'f'*32))))]
        self.assertEqual(len({p.review()['request_id'] for p in variants}),len(variants))
        for p in variants:self.assertLessEqual(len(p.review()['job_id']),100)

    def test_prepared_intent_maps_only_selected_handle_and_byte_range(self):
        v=json.loads(intent(offset=400,limit=32).wire)
        self.assertEqual(v['request']['operation'],'read_file');self.assertEqual(v['request']['payload'],dict(path='notes/input.txt',expected_sha256='a'*64,offset=400,limit=32))
        for changes in ({'source_id':'foreign'},{'offset':501},{'offset':-1},{'limit':129},{'limit':True},{'call_id':'../bad'}):
            with self.assertRaises(ValueError):intent(**changes)
        task,attempt=task_attempt()
        for field,value in [('task_id','foreign'),('selection_sha256','0'*64),('owner_epoch','bad'),('entry_id','0'*64),('attempt',True)]:
            with self.assertRaises(ValueError):intent(task,dict(attempt,**{field:value}))

    def test_strict_workspace_proposals_never_accept_mixed_mutations(self):
        s=selected();read=dict(call_id='one',operation='read_workspace',arguments=dict(source_id='source-a',offset=0,limit=32))
        def encoded(calls):return json.dumps(dict(schema=policy.PROPOSAL_SCHEMA,calls=calls))
        page=dict(call_id='page',operation='workspace_sources',arguments=dict(after=0,limit=1))
        self.assertEqual(len(policy.parse_workspace_proposal(encoded([page,read]),s)['calls']),2)
        for calls in ([read,read],[read,dict(page,operation='write_file')],[dict(read,arguments=dict(read['arguments'],path='other.txt'))],
                [dict(read,arguments=dict(read['arguments'],source_id='foreign'))],[dict(page,arguments=dict(after=17,limit=1))]):
            with self.assertRaises(ValueError):policy.parse_workspace_proposal(encoded(calls),s)
        with self.assertRaises(ValueError):policy.parse_workspace_proposal('{"schema":1,"schema":2,"calls":[]}',s)


class WorkspaceInputTests(unittest.TestCase):
    def setUp(self):
        self.base=fixtures.ChatRuntimeTests();self.base.setUp();self.addCleanup(self.base.doCleanups)
        self.owner=self.base.catalog;self.q=self.base.q;self.h=self.owner.open_history(self.base.a)

    def enqueue(self,**changes):
        identity=dict(IDENTITY);plan=prepare_plan(self.base.runtime,self.owner,self.base.a)
        args=dict(identity=identity,plan=plan,workspace_selection=selected(self.q.scope));args.update(changes)
        return self.q.enqueue('Read selected notes',**args),plan,identity

    def test_v1_v2_v3_serialization_remains_exact(self):
        saved=self.h.save_context(dict(instructions='Keep',references=[]),expected_version=self.h.context()['version'],request_id='ctx')
        for number in (1,2,3):
            ident=dict(IDENTITY,request_id=str(number));plan=prepare_plan(self.base.runtime,self.owner,self.base.a)
            context=saved['context']['reference'] if number==2 else None;p=history_reader_policy() if number==3 else None
            r=self.q.enqueue('Original',identity=ident,plan=plan,context=context,reader_policy=p)['receipt']
            expected=dict(schema=f'aurora.chat-input.v{number}',scope=self.q.scope,message=dict(identity=ident,text='Original'),plan=plan.to_dict(),plan_sha256=plan.sha256)
            if context:expected['context_reference']=context
            if p:expected['reader_task']=reader_task(self.q.scope,ident,p)
            self.assertEqual(self.q._row(r['entry_id'])['text'],canonical(expected).decode());self.assertNotIn('workspace_task',r)

    def test_selection_and_receipt_detach_without_leaking_full_policy(self):
        selection=selected(self.q.scope);result,_,_=self.enqueue(workspace_selection=selection);r=result['receipt']
        text=self.q._row(r['entry_id'])['text'];selection['manifest']['entries'][0]['label']='Changed';r['workspace_task']['policy']['limits']['tool_calls']=1
        value=self.q.read(r['entry_id'],r['version']);self.assertEqual(value['schema'],'aurora.chat-input.v4')
        self.assertEqual(self.q._row(r['entry_id'])['text'],text);self.assertEqual(value['workspace_task']['selection']['policy']['limits']['tool_calls'],4)
        self.assertNotIn('synthetic-workspace',json.dumps(self.q.inspect()));self.assertEqual(r['workspace_execution'],'explicit_run_workspace_only')
        self.assertFalse(self.base.calls)

    def test_duplicate_and_changed_selection_remain_one_input(self):
        result,plan,identity=self.enqueue();row=result['receipt'];before=self.q._row(row['entry_id'])['text']
        same=self.q.enqueue('Read selected notes',identity=identity,plan=plan,workspace_selection=selected(self.q.scope))
        self.assertTrue(same['duplicate_suppressed'])
        for selection in (None,selected(self.q.scope,revision=2),selected(self.q.scope,direct_service_id='service-b')):
            with self.assertRaises(ValueError):self.q.enqueue('Read selected notes',identity=identity,plan=plan,workspace_selection=selection)
        self.assertEqual(self.q.pending()['total'],1);self.assertEqual(self.q._row(row['entry_id'])['text'],before)

    def test_foreign_and_combined_profiles_refuse_before_admission(self):
        with self.assertRaises(ValueError):self.enqueue(workspace_selection=selected())
        with self.assertRaises(ValueError):self.enqueue(reader_policy=history_reader_policy())
        self.assertEqual(self.q.pending()['total'],0)

    def test_payload_tampering_and_old_schema_downgrade_reject(self):
        result,_,_=self.enqueue();r=result['receipt'];value=self.q.read(r['entry_id'],r['version'])
        for field,bad in [('task_id','changed'),('selection_sha256','0'*64),('policy_source','model')]:
            altered=deepcopy(value);altered['workspace_task'][field]=bad
            with self.assertRaises(ValueError):decode_input(canonical(altered).decode(),self.q.scope)
        for schema in ('aurora.chat-input.v1','aurora.chat-input.v2','aurora.chat-input.v3'):
            with self.assertRaises(ValueError):decode_input(canonical(dict(value,schema=schema)).decode(),self.q.scope)

    def test_plain_claim_runtime_and_delivery_writer_cannot_run_workspace(self):
        result,_,_=self.enqueue();r=result['receipt'];before=self.h.inspect()['total_events']
        with patch('aurora_direct_routes.DirectRoutes.submit',side_effect=AssertionError('direct dispatch')):
            with self.assertRaises(ChatCatalogBlocked):self.q.claim(r['entry_id'],r['version'])
            with self.assertRaises(ChatCatalogBlocked):self.base.run_one(r)
            with self.assertRaises(ValueError):self.h.delivery_writer(r['entry_id'],r['version'])
        self.assertFalse(self.base.calls);self.assertEqual(self.h.inspect()['total_events'],before);self.assertEqual(self.q.pending()['total'],1)

    def test_restart_holds_selection_and_inspects_without_reactivation(self):
        result,plan,identity=self.enqueue();r=result['receipt'];self.h.record_input(r['entry_id'],r['version'])
        self.owner.close();self.owner=self.base.catalog=ChatCatalog(self.base.root/'catalog',legacy_root=self.base.root/'legacy',allow_settings=True)
        self.q=self.base.q=self.owner.open_inputs(self.base.a);self.h=self.owner.open_history(self.base.a)
        held=self.q.inspect()['entries'][0];self.assertEqual(held['phase'],'held');self.assertEqual(self.q.pending()['total'],0)
        self.assertEqual(held['workspace_task'],r['workspace_task']);self.assertNotEqual(held['workspace_attempt']['owner_epoch'],r['workspace_attempt']['owner_epoch'])
        self.assertTrue(self.q.enqueue('Read selected notes',identity=identity,plan=plan,workspace_selection=selected(self.q.scope))['duplicate_suppressed'])
        with self.assertRaises(ValueError):self.q.read(r['entry_id'],r['version'])
        self.assertFalse(self.base.calls)

    def test_cancel_and_explicit_retry_keep_task_and_increment_attempt(self):
        result,_,_=self.enqueue();r=result['receipt'];cancel=self.q.cancel(r['entry_id'],r['version'])
        retry=self.q.retry(r['entry_id'],cancel['version'])
        self.assertEqual(retry['workspace_task'],r['workspace_task']);self.assertEqual(retry['attempt'],2)
        with self.assertRaises(ChatCatalogBlocked):self.q.claim(retry['entry_id'],retry['version'])

    def test_responses_plan_refuses_without_queue_or_transport_change(self):
        plan=prepare_plan(self.base.runtime,self.owner,self.base.a,request_overrides={'model.transport':'responses'})
        with self.assertRaises(ValueError):self.enqueue(plan=plan)
        self.assertEqual(self.q.pending()['total'],0);self.assertFalse(self.base.calls)

    def test_shared_direct_journal_conflicts_on_changed_provenance_and_arguments(self):
        journal=MutationAdmissionJournal(self.base.root/'direct-journal');first=intent()
        def reserve(p):
            r=json.loads(p.wire)['request'];return journal.reserve(p.admission_text(),client_id='aurora-direct-tools-v1',request_id=r['request_id'],message_id=r['job_id'],command_name='DIRECT_READ_FILE')
        self.assertEqual(reserve(first)['decision'],'admitted')
        self.assertEqual(reserve(first)['decision'],'duplicate_uncertain')
        for changed in (intent(offset=1),intent(*task_attempt(selected(revision=2))),intent(response_reference=dict(REFERENCE,event_hash='a'*64))):
            self.assertEqual(reserve(changed)['decision'],'request_conflict')


class WorkspacePanelCompatibilityTests(unittest.TestCase):
    def test_declared_workspace_row_is_labeled_and_cannot_run(self):
        b=panel_fixtures.ComposerTests();b.setUp();self.addCleanup(b.doCleanups)
        b.host.owner['capabilities']=[c for c in b.host.owner['capabilities'] if c!='selected_workspace_reader']
        owner=b.base.base.base.catalog;q=owner.open_inputs(b.base.a)
        r=q.enqueue('Pending workspace',identity=IDENTITY,plan=prepare_plan(b.base.base.base.runtime,owner,b.base.a),workspace_selection=selected(q.scope))['receipt']
        b.c.inspect_queue(0);b.drain();b.c.queue.selection_set(r['entry_id']);b.c.controls()
        self.assertEqual(str(b.c.run_button['state']),'disabled');self.assertEqual(b.c.run_button['text'],'Run unavailable')
        self.assertIn('Workspace',b.c.queue.item(r['entry_id'])['values']);self.assertIn('unavailable on this controller',b.c.selected_note.get())
        calls=len(b.base.client.calls);b.c.run_selected();b.drain();self.assertEqual(len(b.base.client.calls),calls)
        self.assertFalse(b.base.base.base.calls)


if __name__=='__main__':unittest.main()
