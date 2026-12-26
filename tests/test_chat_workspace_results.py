"""WB1b saved workspace bytes and two-store gaps using guarded real local owners."""
from copy import deepcopy
import hashlib
import json
import os
import unittest
import uuid
from unittest.mock import patch

from aurora_chat_catalog import ChatCatalog,ChatCatalogBlocked
from aurora_chat_runtime import prepare_plan,run_input
from aurora_chat_workspace_policy import workspace_selection,workspace_policy,PROPOSAL_SCHEMA
from aurora_chat_workspace_results import ChatWorkspaceResults,inspect_workspace_call
from aurora_direct_files import _WindowsFiles,inspect_direct_directory
from aurora_execution_history import canonical
from tests import test_chat_runtime as chats
from tests import test_direct_runtime as direct
from tests.test_chat_reader import reference


def read_call(call_id='read',offset=0,limit=100):return dict(call_id=call_id,operation='read_workspace',arguments=dict(source_id='source',offset=offset,limit=limit))
def metadata(call_id='sources'):return dict(call_id=call_id,operation='workspace_sources',arguments=dict(after=0,limit=1))


@unittest.skipUnless(os.name=='nt','Windows NTFS scoped direct backend')
class WorkspaceResultsTests(unittest.TestCase):
    def setUp(self):
        self.c=chats.ChatRuntimeTests();self.c.setUp();self.addCleanup(self.c.doCleanups)
        self.d=direct.DirectRuntimeTests();self.d.setUp();self.addCleanup(self.d.doCleanups)
        self.d.b['limits']['timeout_seconds']=30;self.d.policy.write_bytes(canonical(self.d.b));self.service=self.d.select()
        self.h=self.c.catalog.open_history(self.c.a);self.q=self.c.q;self.serial=0;self.sessions=[]
        self.addCleanup(lambda:[s.close() for s in self.sessions])

    def start(self,data=b'hello private-token world',limits=None,**kw):
        self.data=data;(self.d.workspace/'input.txt').write_bytes(data);self.serial+=1
        selection=workspace_selection(self.h.scope,revision=1,controller_session='guarded368',direct_service_id=self.service.service_id,
            direct_binding=self.service.binding,workspace_identity=inspect_direct_directory(self.d.workspace),
            receipt_root=str(self.d.state),receipt_identity=inspect_direct_directory(self.d.state),
            sources=[dict(source_id='source',label=kw.pop('label','Fixture'),path=kw.pop('path','input.txt'),expected_sha256=hashlib.sha256(data).hexdigest(),source_bytes=kw.pop('declared_bytes',len(data)))],
            policy=workspace_policy(limits=dict(excerpt_bytes=1024,deadline_seconds=30,**(limits or {}))))
        self.selection=selection
        r=self.q.enqueue('Read the selected evidence',identity=dict(client_id='workspace368',request_id=str(self.serial),message_id=str(self.serial)),
            plan=prepare_plan(self.c.runtime,self.c.catalog,self.c.a),workspace_selection=selection)['receipt'];self.input=r
        s=ChatWorkspaceResults(self.h,r['entry_id'],r['version'],check=kw.pop('check',lambda:None),**kw);self.sessions.append(s);return s

    def response(self,s,calls=None,content=None,request_id=None):
        value=s.record_response(request_id or 'turn-'+uuid.uuid4().hex,hashlib.sha256(b'guarded prepared request').hexdigest(),
            content if content is not None else canonical(dict(schema=PROPOSAL_SCHEMA,calls=calls or [read_call()])).decode())
        return reference(value['receipt']),value

    def reserve(self,s,calls=None):
        ref,_=self.response(s,calls);r=s.reserve_call(ref,(calls or [read_call()])[0]['call_id']);return ref,reference(r['receipt']),r

    def dispatch(self,s,r):
        selected=json.loads(s.task)['selection']
        return self.service.run_scoped_read(canonical(r['direct_request']),self.d.domain.token(),
            expected_service_id=selected['direct_service_id'],expected_binding_sha256=selected['direct_binding_sha256'],
            workspace_identity=selected['workspace_identity'],receipt_identity=selected['receipt_identity'],check_association=s.check_current)

    def publish(self,s,ref,value,sanitize=lambda t:t):return s.publish_result(ref,delivery=value,direct_service=self.service,sanitize=sanitize)

    def reopen(self):
        self.c.catalog.close();self.c.catalog=ChatCatalog(self.c.root/'catalog',legacy_root=self.c.root/'legacy',allow_settings=True)
        self.h=self.c.catalog.open_history(self.c.a);self.q=self.c.q=self.c.catalog.open_inputs(self.c.a)

    def gap(self,response,call_id='read'):
        result=inspect_workspace_call(self.h,response,call_id);self.assertEqual(result['status'],'result_publication_gap')
        self.assertIsNone(result['result']);self.assertFalse(result['replay_attempted']);return result

    def test_exact_sanitized_bytes_lineage_and_restart_without_source(self):
        s=self.start();response,ref,r=self.reserve(s);value=self.dispatch(s,r)
        result=self.publish(s,ref,value,lambda t:t.replace('private-token','[redacted]'))
        self.assertTrue(result['result']['redacted']);self.assertEqual(result['result']['text'],'hello [redacted] world')
        self.assertEqual(result['emitted_bytes'],len(result['serialized_result'].encode()))
        self.assertNotIn('private-token',canonical(self.h._load()['events']).decode());self.assertFalse(result['included_in_model_context'])
        self.assertEqual(result['direct_reference']['request_id'],r['direct_request']['request_id'])
        (self.d.workspace/'input.txt').unlink();self.service.close();self.reopen()
        with patch.object(_WindowsFiles,'read',side_effect=AssertionError('no source reread')):
            restored=inspect_workspace_call(self.h,response,'read')
        self.assertEqual(restored['serialized_result'],result['serialized_result']);self.assertFalse(self.c.calls)

    def test_call_reservation_has_no_dispatch_or_claim_grant(self):
        s=self.start();_,_,r=self.reserve(s)
        self.assertFalse(r['execution_authorized']);self.assertIsNone(self.service.owner)
        with self.assertRaises(ChatCatalogBlocked):self.q.claim(self.input['entry_id'],self.input['version'])
        with self.assertRaises((ValueError,ChatCatalogBlocked)):run_input(self.c.runtime,self.c.catalog,self.c.a,self.input['entry_id'],self.input['version'])
        self.assertFalse(self.c.calls)

    def test_metadata_has_no_disk_body_or_owner_access(self):
        s=self.start();response,ref,_=self.reserve(s,[metadata()])
        with patch.object(_WindowsFiles,'read',side_effect=AssertionError('metadata does not read')):
            result=s.publish_result(ref)
        self.assertEqual(result['result']['entries'][0]['source_id'],'source');self.assertNotIn('private-token',result['serialized_result'])
        self.assertIsNone(result['direct_reference']);self.assertIsNone(self.service.owner)
        self.assertEqual(inspect_workspace_call(self.h,response,'sources')['status'],'recorded')

    def test_result_duplicate_does_not_sanitize_twice_and_changed_bytes_reject(self):
        s=self.start();_,ref,r=self.reserve(s);v=self.dispatch(s,r);first=self.publish(s,ref,v)
        again=self.publish(s,ref,v,lambda t:(_ for _ in ()).throw(AssertionError('no repeat sanitizer')))
        self.assertTrue(again['duplicate']);self.assertEqual(first['serialized_result'],again['serialized_result'])
        with self.assertRaises(ValueError):self.publish(s,ref,dict(v,output=b'changed'))

    def test_response_duplicate_conflicts_and_call_cannot_be_reserved_again(self):
        s=self.start();rid='turn-'+uuid.uuid4().hex;content=canonical(dict(schema=PROPOSAL_SCHEMA,calls=[read_call()])).decode()
        ref,_=self.response(s,content=content,request_id=rid);_,dup=self.response(s,content=content,request_id=rid)
        self.assertTrue(dup['receipt']['duplicate'])
        with self.assertRaises(ValueError):self.response(s,content=content+' ',request_id=rid)
        s.reserve_call(ref,'read')
        with self.assertRaises(ChatCatalogBlocked):s.reserve_call(ref,'read')
        with self.assertRaises(ValueError):self.response(s,[metadata()])

    def test_invalid_or_mixed_proposals_never_reserve(self):
        for content in ('hello','RUN_DIRECT_TOOL()','{"schema":"wrong","calls":[]}',canonical(dict(schema=PROPOSAL_SCHEMA,calls=[read_call(),dict(call_id='bad',operation='run_process',arguments={})])).decode()):
            s=self.start();ref,result=self.response(s,content=content);self.assertEqual(result['decision']['kind'],'inert')
            with self.assertRaises(ValueError):s.reserve_call(ref,'read')
        self.assertIsNone(self.service.owner)

    def test_cancelled_input_during_unlocked_sanitizer_withholds_result(self):
        s=self.start();response,ref,r=self.reserve(s);v=self.dispatch(s,r)
        def clean(t):
            self.assertFalse(self.h.catalog._lock._is_owned());self.assertFalse(self.service.lock._is_owned())
            self.q.cancel(self.input['entry_id'],self.input['version']);return t
        with self.assertRaises((ValueError,ChatCatalogBlocked)):self.publish(s,ref,v,clean)
        self.gap(response)

    def test_foreign_history_head_during_sanitizer_leaves_gap(self):
        s=self.start();response,ref,r=self.reserve(s);v=self.dispatch(s,r)
        def clean(t):
            row,_,_=self.c.enqueue(request='external',text='independent input');self.h.record_input(row['entry_id'],row['version']);return t
        with self.assertRaises(ChatCatalogBlocked):self.publish(s,ref,v,clean)
        self.gap(response)

    def test_service_close_during_sanitizer_withholds_result(self):
        s=self.start();response,ref,r=self.reserve(s);v=self.dispatch(s,r)
        def clean(t):self.service.close();return t
        with self.assertRaises(ValueError):self.publish(s,ref,v,clean)
        self.gap(response)

    def test_changed_root_before_publication_rejects_identical_bytes(self):
        s=self.start();response,ref,r=self.reserve(s);v=self.dispatch(s,r)
        target=self.d.root/'old-workspace';self.assertTrue(target.resolve().is_relative_to(self.d.root.resolve()))
        self.d.workspace.rename(target);self.d.workspace.mkdir();(self.d.workspace/'input.txt').write_bytes(self.data)
        with self.assertRaises(ValueError):self.publish(s,ref,v)
        self.gap(response)

    def test_root_lease_covers_sanitization_and_chat_append(self):
        s=self.start();_,ref,r=self.reserve(s);v=self.dispatch(s,r);observed=[];append=self.h._store.append
        def verify():
            target=self.d.root/'moved';self.assertTrue(target.resolve().is_relative_to(self.d.root.resolve()))
            with self.assertRaises(OSError):self.d.workspace.rename(target)
            observed.append(True)
        def clean(t):verify();return t
        def save(*a,**kw):
            if a[1]=='chat_workspace_result':verify()
            return append(*a,**kw)
        with patch.object(self.h._store,'append',save):self.publish(s,ref,v,clean)
        self.assertEqual(len(observed),2)

    def test_direct_terminal_saved_without_output_is_gap_not_reread(self):
        s=self.start();response,ref,r=self.reserve(s);v=self.dispatch(s,r)
        with self.assertRaises(ValueError):self.publish(s,ref,dict(v,output=None))
        self.reopen();self.gap(response)
        with patch.object(_WindowsFiles,'read',side_effect=AssertionError('no reread')):
            duplicate=self.service.run(canonical(r['direct_request']),self.d.domain.token())
        self.assertTrue(duplicate['receipt']['duplicate_suppressed'])

    def test_direct_terminal_ack_lost_preserves_gap_and_duplicate(self):
        s=self.start();response,_,r=self.reserve(s);self.service._open();journal=self.service.owner.direct_routes.journal;record=journal.record_terminal
        def lost(receipt):record(receipt);raise OSError('lost direct acknowledgement')
        with patch.object(journal,'record_terminal',lost),self.assertRaises(ValueError):self.dispatch(s,r)
        self.gap(response);self.service.close();self.service=self.d.select()
        with patch.object(_WindowsFiles,'read',side_effect=AssertionError('no replay')):
            result=self.service.run(canonical(r['direct_request']),self.d.domain.token())
        self.assertTrue(result['receipt']['duplicate_suppressed'])

    def test_chat_result_save_before_and_after_ack_failure(self):
        for saved in (False,True):
            with self.subTest(saved=saved):
                s=self.start();response,ref,r=self.reserve(s);v=self.dispatch(s,r);append=self.h._store.append
                def fail(*a,**kw):
                    if a[1]=='chat_workspace_result':
                        if saved:append(*a,**kw)
                        raise OSError('lost Chat acknowledgement')
                    return append(*a,**kw)
                with patch.object(self.h._store,'append',fail),self.assertRaises(OSError):self.publish(s,ref,v)
                self.assertTrue(self.h.faulted);self.reopen()
                with patch.object(_WindowsFiles,'read',side_effect=AssertionError('no source reconstruction')):
                    result=inspect_workspace_call(self.h,response,'read')
                self.assertEqual(result['status'],'recorded' if saved else 'result_publication_gap')

    def test_call_saved_then_ack_lost_never_returns_dispatch_ticket(self):
        s=self.start();response,_=self.response(s);append=self.h._store.append
        def fail(*a,**kw):
            result=append(*a,**kw)
            if a[1]=='chat_workspace_call':raise OSError('call acknowledgement lost')
            return result
        with patch.object(self.h._store,'append',fail),self.assertRaises(OSError):s.reserve_call(response,'read')
        self.assertIsNone(self.service.owner);self.reopen();self.gap(response)

    def test_invalid_utf8_is_labeled_unavailable_without_sanitizer(self):
        s=self.start('é'.encode());_,ref,r=self.reserve(s,[read_call(limit=1)]);v=self.dispatch(s,r)
        result=self.publish(s,ref,v,lambda t:(_ for _ in ()).throw(AssertionError('no invalid text')))
        self.assertEqual(result['result']['reason'],'invalid_utf8');self.assertIsNone(result['result']['text'])
        self.assertEqual(result['result']['read_bytes'],1);self.assertEqual(result['result']['omitted_after'],1)

    def test_expanding_sanitizer_is_bounded_and_bad_sanitizer_leaves_gap(self):
        s=self.start(limits={'result_bytes':1024});_,ref,r=self.reserve(s);v=self.dispatch(s,r)
        result=self.publish(s,ref,v,lambda t:'expanded'*1000)
        self.assertEqual(result['result']['reason'],'result_byte_budget_exceeded');self.assertLessEqual(result['emitted_bytes'],1024)
        s=self.start();response,ref,r=self.reserve(s);v=self.dispatch(s,r)
        with self.assertRaises(ValueError):self.publish(s,ref,v,lambda t:None)
        self.gap(response)

    def test_budget_and_capacity_reject_before_io(self):
        s=self.start(limits={'result_bytes':1});response,_=self.response(s)
        with self.assertRaises(ValueError):s.reserve_call(response,'read')
        self.assertIsNone(self.service.owner)
        s=self.start();response,_=self.response(s)
        with patch('aurora_chat_history.MAX_EVENTS',len(self.h._load()['events'])+1),self.assertRaises(ValueError):s.reserve_call(response,'read')
        self.assertIsNone(self.service.owner)

    def test_deadline_and_reconstructed_publisher_cannot_reset_limits(self):
        now=[1.0];s=self.start(clock=lambda:now[0]);response,_=self.response(s)
        with self.assertRaises(ChatCatalogBlocked):ChatWorkspaceResults(self.h,self.input['entry_id'],self.input['version'],check=lambda:None)
        now[0]=32
        with self.assertRaises(ChatCatalogBlocked):s.reserve_call(response,'read')
        self.reopen();row=self.q.inspect()['entries'][0]
        with self.assertRaises((ValueError,ChatCatalogBlocked)):ChatWorkspaceResults(self.h,row['entry_id'],row['version'],check=lambda:None)

    def test_response_count_and_tool_id_budget_remain_durable(self):
        s=self.start(limits={'model_requests':1});response,ref,_=self.reserve(s,[metadata()]);s.publish_result(ref)
        with self.assertRaises(ValueError):self.response(s,[metadata('two')])
        self.assertEqual(inspect_workspace_call(self.h,response,'sources')['status'],'recorded')

    def test_foreign_scope_and_terminal_or_bytes_mismatch_reject(self):
        s=self.start();response,ref,r=self.reserve(s);v=self.dispatch(s,r)
        for change in (dict(output=b'bad'),dict(output_destination='legacy'),dict(receipt=dict(v['receipt'],request_id='foreign'))):
            with self.subTest(change=list(change)),self.assertRaises(ValueError):self.publish(s,ref,dict(v,**change))
        with self.assertRaises(ValueError):s.publish_result(dict(ref,event_hash='0'*64),delivery=v,direct_service=self.service,sanitize=lambda t:t)
        self.gap(response)

    def test_reducer_rejects_changed_text_proof_boolean_and_extra_fields(self):
        s=self.start(b'x');_,ref,r=self.reserve(s);self.publish(s,ref,self.dispatch(s,r));state=self.h._load();event=state['events'][-1]
        from aurora_chat_workspace_results import apply_workspace_event
        before=deepcopy(state);before['events']=before['events'][:-1];before['workspace_results']={}
        changes=[lambda p:p['result'].update(text='forged'),lambda p:p['result'].update(read_bytes=True),
                 lambda p:p['direct_reference'].update(intent_sha256='0'*64),lambda p:p.update(extra=True)]
        for change in changes:
            value=deepcopy(event);change(value['payload'])
            with self.assertRaises(ValueError):apply_workspace_event(deepcopy(before),value,self.h.scope)

    def test_empty_source_and_changed_file_after_read_use_delivered_snapshot(self):
        for data in (b'',b'exact snapshot'):
            s=self.start(data);_,ref,r=self.reserve(s);v=self.dispatch(s,r)
            (self.d.workspace/'input.txt').write_bytes(b'changed later')
            result=self.publish(s,ref,v);self.assertEqual(result['result']['text'],data.decode())

    def test_failed_direct_terminal_cannot_be_published_as_text(self):
        s=self.start();response,ref,r=self.reserve(s);(self.d.workspace/'input.txt').write_bytes(b'wrong source revision')
        v=self.dispatch(s,r)
        with self.assertRaises(ValueError):self.publish(s,ref,v)
        self.gap(response)

    def test_sanitizer_cannot_reenter_publication_and_reservation_releases(self):
        s=self.start();_,ref,r=self.reserve(s);v=self.dispatch(s,r)
        def clean(t):
            with self.assertRaises(ChatCatalogBlocked):self.publish(s,ref,v)
            return t
        result=self.publish(s,ref,v,clean)
        self.assertEqual(result['status'],'recorded');self.assertFalse(s.publishing)

    def test_oversize_metadata_is_rejected_before_call_reservation(self):
        s=self.start(limits={'result_bytes':1024},path='x'*800,label='y'*160);response,_=self.response(s,[metadata()])
        with self.assertRaises(ValueError):s.reserve_call(response,'sources')
        self.assertEqual(inspect_workspace_call(self.h,response,'sources')['status'],'not_recorded');self.assertIsNone(self.service.owner)

    def test_wrong_declared_source_size_rejects_before_sanitizing(self):
        s=self.start(declared_bytes=1000);response,ref,r=self.reserve(s);v=self.dispatch(s,r)
        with self.assertRaisesRegex(ValueError,'byte count'):
            self.publish(s,ref,v,lambda t:(_ for _ in ()).throw(AssertionError('no sanitizer')))
        self.gap(response)
