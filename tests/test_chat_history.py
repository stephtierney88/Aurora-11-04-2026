"""Synthetic Chat originals/delivery evidence; no runtime/provider/GUI imports."""
from copy import deepcopy
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from aurora_chat_catalog import ChatCatalog, ChatCatalogBlocked
from aurora_chat_history import ChatHistory, event_identity, verify_event
from aurora_delivery_receipts import TurnDelivery
from aurora_message_routes import message_route_intent
from aurora_provider_failures import ProviderFailure

OWNED=[]


class ChatHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='aurora-chat-history341-');self.base=Path(self.temp.name)
        self.legacy=self.base/'legacy';self.legacy.mkdir();(self.legacy/'keep.txt').write_text('keep')
        self.root=self.base/'catalog';self.owners=[];self.children=[];self.addCleanup(self.cleanup)
        self.owner=self.open();self.a=self.owner.create('A',request_id='a')['chat']['chat_id']
        self.b=self.owner.create('B',request_id='b')['chat']['chat_id'];self.q=self.owner.open_inputs(self.a)
        self.ident=dict(client_id='history-test',request_id='one',message_id='one')
        self.plan=self.owner.settings.plan(self.a)
        self.input=self.q.enqueue('  Exact original 猫\n',identity=self.ident,plan=self.plan)['receipt']
        self.h=self.owner.open_history(self.a)

    def open(self):
        owner=ChatCatalog(self.root,legacy_root=self.legacy,allow_settings=True);self.owners.append(owner);return owner

    def cleanup(self):
        for owner in self.owners:owner.close()
        for p in self.children:
            if p.poll() is None:p.terminate();p.communicate(timeout=5)
        self.temp.cleanup();self.assertFalse(self.base.exists())

    def writer(self,receipt=None):
        receipt=receipt or self.input
        return self.h.delivery_writer(receipt['entry_id'],receipt['version'])

    def turn(self,receipt=None):
        receipt=receipt or self.input
        return TurnDelivery(self.writer(receipt),[receipt['identity']],route_intent=receipt['route_intent'])

    def submit(self,receipt=None):
        turn=self.turn(receipt);turn.emit('preparing');turn.emit('prepared',model='fixture')
        turn.resolved_auth_mode='openai_chatgpt';turn.emit('submitted')
        self.assertEqual(turn.receipt_errors,0);return turn

    def record(self):return self.h.record_input(self.input['entry_id'],self.input['version'])
    def read(self,receipt):return self.h.read(receipt['event_id'],receipt['event_hash'])

    def test_original_is_exact_detached_and_duplicate_across_settings_changes(self):
        first=self.record();payload=self.read(first)['payload']['input']
        self.assertEqual(payload['message']['text'],'  Exact original 猫\n');self.assertEqual(payload['plan'],self.plan.to_dict())
        payload['message']['text']='mutated';self.assertNotEqual(self.read(first)['payload']['input'],payload)
        state=self.owner.settings.inspect(self.a)
        self.owner.settings.save(self.a,{'auth.mode':'api_key'},expected_version=state['version'],request_id='switch')
        duplicate=self.record();self.assertTrue(duplicate['duplicate']);self.assertEqual(first['event_hash'],duplicate['event_hash'])
        self.assertEqual(self.h.inspect()['total_events'],2)
        self.assertEqual((self.legacy/'keep.txt').read_text(),'keep')

    def test_synthetic_turn_response_and_terminal_are_separate_evidence(self):
        turn=self.submit();response=self.h.record_response('Exact assistant 猫\n',turn.response_origin())
        self.assertEqual(self.read(response)['payload']['row']['content'],'Exact assistant 猫\n')
        before=self.h.inspect()['turns'][0]
        self.assertTrue(before['response_recorded']);self.assertEqual(before['outcome'],'unresolved')
        self.assertEqual(response['inference_request_id'],turn.inference_request_id)
        self.assertEqual(response['input_event_id'],before['input_event_id'])
        self.assertEqual(response['entry_id'],self.input['entry_id'])
        turn.emit('responded',provider_model='reported-fixture')
        after=self.h.inspect()['turns'][0];self.assertEqual(after['outcome'],'responded')
        self.assertEqual(after['command_completion'],'not_established');self.assertEqual(turn.receipt_errors,0)
        self.assertEqual(self.q.inspect()['entries'][0]['phase'],'queued')  # Evidence never mutates queue state.

    def test_metadata_paging_and_exact_reads_survive_reopen(self):
        self.record();turn=self.submit();receipt=self.h.record_response('PRIVATE_RESPONSE',turn.response_origin())
        page=self.h.inspect(limit=2);self.assertEqual(page['next_after'],2)
        self.assertNotIn('PRIVATE_RESPONSE',json.dumps(page));self.assertNotIn('Exact original',json.dumps(page))
        before=self.read(receipt);self.owner.close();self.owner=self.open();self.h=self.owner.open_history(self.a)
        self.assertEqual(self.read(receipt),before);self.assertEqual(self.h.inspect()['turns'][0]['outcome'],'unresolved')
        self.assertEqual(self.owner.open_inputs(self.a).pending()['total'],0)
        self.assertEqual(self.owner.open_inputs(self.a).inspect()['entries'][0]['phase'],'held')

    def test_same_local_ids_in_two_chats_do_not_cross_bind(self):
        first=self.record();other=self.owner.open_history(self.b);q=self.owner.open_inputs(self.b)
        inp=q.enqueue('other',identity=self.ident,plan=self.owner.settings.plan(self.b))['receipt']
        with self.assertRaises(ValueError):other.record_input(inp['entry_id'],self.input['version'])
        second=other.record_input(inp['entry_id'],inp['version'])
        self.assertNotEqual(first['event_id'],second['event_id'])
        with self.assertRaises(KeyError):other.read(first['event_id'],first['event_hash'])
        turn=self.submit()
        with self.assertRaises(ValueError):other.record_response('foreign',turn.response_origin())

    def test_missing_or_wrong_event_version_is_explicit(self):
        first=self.record()
        for version in (None,'','0'*64):
            with self.assertRaises(ValueError):self.h.read(first['event_id'],version)
        with self.assertRaises(KeyError):self.h.read('missing','0'*64)
        for args in ({'limit':0},{'limit':101},{'after':-1},{'after':True}):
            with self.assertRaises(ValueError):self.h.inspect(**args)

    def test_response_duplicate_and_conflict_do_not_add_events(self):
        turn=self.submit();origin=turn.response_origin();r=self.h.record_response('answer',origin)
        turn.emit('responded');before=self.h.inspect()['total_events']
        self.assertTrue(self.h.record_response('answer',origin)['duplicate'])
        with self.assertRaises(ValueError):self.h.record_response('changed',origin)
        self.assertEqual(before,self.h.inspect()['total_events']);self.assertEqual(self.read(r)['payload']['row']['content'],'answer')

    def test_delivery_duplicate_and_changed_sequence_payload_conflict(self):
        writer=self.writer();captured=[]
        turn=TurnDelivery(lambda kind,**fields:captured.append((kind,fields)),[self.ident],route_intent=message_route_intent('openai_chatgpt'))
        turn.emit('preparing');kind,fields=captured[0]
        first=writer(kind,**fields);self.assertTrue(writer(kind,**fields)['duplicate'])
        with self.assertRaises(ValueError):writer(kind,**dict(fields,reason='changed'))
        self.assertEqual(self.h.inspect()['total_events'],3);self.assertEqual(self.read(first)['payload']['evidence']['phase'],'preparing')

    def test_identity_route_sequence_and_remote_claims_rejected(self):
        writer=self.writer();captured=[]
        turn=TurnDelivery(lambda kind,**fields:captured.append((kind,fields)),[self.ident],route_intent=message_route_intent('openai_chatgpt'))
        turn.emit('preparing');kind,fields=captured[0]
        changes=[{'message_id':'foreign'},{'route_intent':message_route_intent('api_key')},
            {'sequence':2},{'phase':'responded'},{'request_started':True},
            {'remote_cancellation_confirmed':True},{'provider_failure':{'made_up':True}},
            {'resolved_auth_mode':'api_key'},{'reason':'x'*501}]
        for change in changes:
            with self.subTest(change=change):
                with self.assertRaises(ValueError):writer(kind,**dict(fields,**change))
        self.assertEqual(self.h.inspect()['total_events'],2)

    def test_response_requires_matching_submitted_turn_and_bounded_text(self):
        turn=self.turn();turn.emit('preparing');turn.emit('prepared')
        origin=dict(schema='aurora.response-origin.v1',inference_request_id=turn.inference_request_id,request_phase='submitted',request_started=True)
        with self.assertRaises(ValueError):self.h.record_response('too soon',origin)
        turn.emit('submitted');origin=turn.response_origin()
        for value in ('','x'*64001,'🐾'*6000,None):
            with self.assertRaises(ValueError):self.h.record_response(value,origin)
        self.assertEqual(turn.receipt_errors,0)

    def test_terminal_and_second_turn_for_same_attempt_are_not_invented(self):
        turn=self.submit();turn.emit('failed');before=self.h.inspect()['total_events']
        with self.assertRaises(ValueError):self.h.record_response('late unaccepted',dict(schema='aurora.response-origin.v1',
            inference_request_id=turn.inference_request_id,request_phase='submitted',request_started=True))
        second=self.turn();second.emit('preparing');self.assertEqual(second.receipt_errors,1)
        self.assertEqual(self.h.inspect()['total_events'],before)

    def test_typed_failure_survives_without_implying_retry(self):
        turn=self.submit();turn.provider_failure=ProviderFailure(transport='api_http',boundary='http_error',http_status=429)
        turn.emit('failed');event=self.h.inspect()['entries'][-1]
        evidence=self.read(event)['payload']['evidence'];self.assertFalse(evidence['provider_failure']['automatic_retry'])
        self.assertEqual(self.h.inspect()['turns'][0]['outcome'],'failed');self.assertEqual(turn.receipt_errors,0)

    def test_explicit_retry_has_separate_attempt_evidence_same_original(self):
        first=self.submit();first.emit('cancelled')
        cancelled=self.q.cancel(self.input['entry_id'],self.input['version'])
        retried=self.q.retry(cancelled['entry_id'],cancelled['version']);second=self.submit(retried)
        self.assertNotEqual(first.inference_request_id,second.inference_request_id)
        state=self.h.inspect();self.assertEqual(state['total_turns'],2)
        originals=[e for e in state['entries'] if e['kind']=='chat_input_original'];self.assertEqual(len(originals),1)
        latest=self.read(state['entries'][-1])['payload'];self.assertEqual(latest['attempt'],2)
        self.assertEqual(latest['identity'],retried['identity'])

    def test_cancelled_and_restart_held_work_cannot_acquire_new_writer(self):
        cancelled=self.q.cancel(self.input['entry_id'],self.input['version'])
        with self.assertRaises(ValueError):self.writer(cancelled)
        retried=self.q.retry(cancelled['entry_id'],cancelled['version']);self.owner.close()
        self.owner=self.open();self.h=self.owner.open_history(self.a);self.q=self.owner.open_inputs(self.a)
        held=self.q.inspect()['entries'][0]
        with self.assertRaises(ValueError):self.writer(held)

    def test_capacity_refuses_new_event_but_retains_exact_duplicate(self):
        receipt=self.record()
        with patch('aurora_chat_history.MAX_EVENTS',2):
            self.assertTrue(self.record()['duplicate'])
            turn=self.turn();turn.emit('preparing');self.assertEqual(turn.receipt_errors,1)
        self.assertEqual(self.h.inspect()['total_events'],2);self.assertEqual(self.read(receipt)['kind'],'chat_input_original')

    def test_response_snapshot_is_operation_local_with_callback_and_write_fences(self):
        turn=self.submit();origin=turn.response_origin()
        with patch.object(self.h,'_load',wraps=self.h._load) as load:
            first=self.h.record_response('answer',origin)
            self.assertEqual(load.call_count,2)  # Fresh source and post-commit readback.
        with patch.object(self.h,'_load',wraps=self.h._load) as load:
            duplicate=self.h.record_response('answer',origin)
            self.assertTrue(duplicate['duplicate']);self.assertEqual(load.call_count,1)
            self.assertEqual(first['event_hash'],duplicate['event_hash'])
        called=[]
        with patch.object(self.h,'_load',wraps=self.h._load) as load:
            self.h.record_response('answer',origin,check=lambda:called.append(True))
            self.assertEqual(load.call_count,2);self.assertEqual(called,[True])

    def test_head_guard_still_verifies_all_rows_and_never_caches_state(self):
        self.record()
        with self.owner._lock:
            state=self.h._load();head=state['head_hash']
            state['events'][1]['payload']['input']['message']['text']='outside mutation'
            with patch.object(self.h,'_apply',wraps=self.h._apply) as reduce, \
                    patch('aurora_chat_history.verify_event',wraps=verify_event) as verify:
                self.assertTrue(self.h._matches_head(head))
                self.assertEqual(verify.call_count,2)
                reduce.assert_not_called()
                loaded=self.h._load()
                self.assertEqual(reduce.call_count,2)
                self.assertNotEqual(loaded['events'][1]['payload']['input']['message']['text'],'outside mutation')
            with patch('aurora_chat_history.MAX_EVENTS',1),self.assertRaises(ValueError):
                self.h._matches_head(head)
            with patch('aurora_chat_history.MAX_BYTES',1),self.assertRaises(ValueError):
                self.h._matches_head(head)

    def test_head_guard_rejects_changed_middle_payload_with_unchanged_tail(self):
        self.submit()
        with self.owner._lock:
            head=self.h._load()['head_hash']
            with closing(sqlite3.connect(self.h._store.path)) as db:
                db.execute('DROP TRIGGER immutable_update')
                db.execute("UPDATE events SET payload='{}' WHERE seq=2")
                db.commit()
                self.assertEqual(db.execute('SELECT event_hash FROM events ORDER BY seq DESC LIMIT 1').fetchone()[0],head)
            with self.assertRaisesRegex(ValueError,'chain mismatch'):
                self.h._matches_head(head)

    def test_head_guard_rejects_changed_middle_header_without_payload_change(self):
        self.submit()
        with self.owner._lock:
            head=self.h._load()['head_hash']
            with closing(sqlite3.connect(self.h._store.path)) as db:
                db.execute('DROP TRIGGER immutable_update')
                db.execute("UPDATE events SET operation_id='foreign' WHERE seq=2")
                db.commit()
            with self.assertRaisesRegex(ValueError,'event hash'):
                self.h._matches_head(head)

    def test_head_guard_cannot_promote_an_unvalidated_digest(self):
        with self.owner._lock:
            previous=self.h._load()['head_hash']
            self.h._store.append(self.a,'foreign_event',dict(scope=self.h.scope,schema='aurora.chat-history.v1'))
            with closing(sqlite3.connect(self.h._store.path)) as db:
                supplied=db.execute('SELECT event_hash FROM events ORDER BY seq DESC LIMIT 1').fetchone()[0]
            self.assertFalse(self.h._matches_head(previous))
            with self.assertRaisesRegex(ValueError,'Unsupported scoped history event'):
                self.h._matches_head(supplied)
            self.assertEqual(self.h._verified_head,previous)

    def test_head_guard_rechecks_marker_database_and_owner_on_every_use(self):
        with self.owner._lock:
            head=self.h._load()['head_hash']
            self.assertTrue(self.h._matches_head(head))
            marker=self.h.marker.read_bytes()
            self.h.marker.write_bytes(b'{}')
            with self.assertRaises(ChatCatalogBlocked):self.h._matches_head(head)
            self.h.marker.write_bytes(marker)
            path=self.h._store.path
            backup=path.with_suffix('.held')
            path.rename(backup);path.write_bytes(backup.read_bytes())
            with self.assertRaises(ChatCatalogBlocked):self.h._matches_head(head)
            self.h.close()
            with self.assertRaises(ChatCatalogBlocked):self.h._matches_head(head)

    def test_ordered_scan_cannot_filter_a_second_conversation_out_of_the_database(self):
        with self.owner._lock:
            head=self.h._load()['head_hash']
            self.h._store.append(self.b,'chat_history_scope',dict(scope=self.h.scope))
            with self.assertRaisesRegex(ValueError,'Foreign conversation'):self.h._matches_head(head)
            with self.assertRaisesRegex(ValueError,'Foreign conversation'):self.h._load()

    def test_utf8_byte_preflight_counts_multibyte_text_and_preserves_originals(self):
        self.record()
        with self.owner._lock:
            head=self.h._load()['head_hash']
            with closing(sqlite3.connect(self.h._store.path)) as db:
                db.execute('DROP TRIGGER immutable_update')
                raw=db.execute('SELECT payload FROM events WHERE seq=2').fetchone()[0]
                visible=json.dumps(json.loads(raw),ensure_ascii=False,separators=(',',':'))
                self.assertIn('猫',visible)
                db.execute('UPDATE events SET payload=? WHERE seq=2',(visible,))
                db.commit()
                total=sum(len(r[0].encode('utf-8')) for r in db.execute('SELECT payload FROM events'))
            with patch('aurora_chat_history.MAX_BYTES',total):
                self.assertTrue(self.h._matches_head(head))
                self.assertEqual(self.h._load()['bytes'],total)
            with patch('aurora_chat_history.MAX_BYTES',total-1):
                with self.assertRaises(ValueError):self.h._matches_head(head)
                with self.assertRaises(ValueError):self.h._load()

    def test_full_event_history_retains_first_and_last_duplicate_after_reopen(self):
        from aurora_chat_history import MAX_EVENTS
        from tests.offline_chat_pressure import seed
        seed(self.h,MAX_EVENTS-2,0)
        config=dict(instructions='Last permitted revision',references=[])
        command=dict(expected_version=self.h.context()['version'],request_id='last')
        saved=self.h.save_context(config,**command)
        self.assertEqual(saved['receipt']['sequence'],MAX_EVENTS)
        self.owner.close()
        owner=self.open();history=owner.open_history(self.a)
        with patch.object(history._store,'append',side_effect=AssertionError('capacity cannot evict or resend')):
            retry=history.save_context(config,**command)
            self.assertTrue(retry['receipt']['duplicate'])
            self.assertEqual(retry['context'],saved['context'])
            self.assertEqual(history.inspect_context_save(config,**command)['save_status'],'confirmed')
            with self.assertRaisesRegex(ValueError,'different intent'):
                history.save_context(dict(config,instructions='changed'),**command)
            with self.assertRaisesRegex(ValueError,'capacity'):
                history.save_context(config,expected_version=saved['context']['version'],request_id='new')
            first=history._load()['context_requests']['seed-1']['payload']
            old=history.save_context(first['config'],expected_version=first['expected_version'],request_id='seed-1')
            self.assertTrue(old['receipt']['duplicate'])
            self.assertEqual(old['context']['revision'],1)
            self.assertEqual(history.context(),saved['context'])

    def test_near_byte_cap_rejects_large_revision_without_losing_space_for_small_one(self):
        from aurora_chat_history import MAX_BYTES,MAX_EVENTS
        from tests.offline_chat_pressure import seed
        seed(self.h,509,16000)
        state=self.h._load();prior=self.h.context()
        self.assertLess(len(state['events']),MAX_EVENTS)
        self.assertTrue(1024<MAX_BYTES-state['bytes']<16000)
        with self.assertRaisesRegex(ValueError,'capacity'):
            self.h.save_context(prior['config'],expected_version=prior['version'],request_id='too-large')
        self.assertEqual(self.h._load()['head_hash'],state['head_hash'])
        saved=self.h.save_context(dict(instructions='Fits',references=[]),
                                  expected_version=prior['version'],request_id='fits')
        self.assertFalse(saved['receipt']['duplicate'])
        self.assertEqual(self.h.read_context(prior['reference']),prior)

    def test_large_history_writer_contention_and_lost_ack_have_distinct_restart_outcomes(self):
        from tests.offline_chat_pressure import seed
        seed(self.h,480,16000)
        version=self.h.context()['version']
        config=dict(instructions='Keep this once',references=[])
        args=dict(expected_version=version,request_id='writer-race')
        with closing(sqlite3.connect(self.h._store.path,timeout=0)) as other:
            other.execute('BEGIN IMMEDIATE')
            try:
                with self.assertRaisesRegex(sqlite3.OperationalError,'locked|busy'):
                    self.h.save_context(config,**args)
                self.assertTrue(self.h.faulted)
            finally:
                other.rollback()
        self.owner.close()
        owner=self.open();h=owner.open_history(self.a)
        self.assertEqual(h.inspect_context_save(config,**args)['save_status'],'not_recorded')
        self.assertEqual(h.context()['version'],version)
        saved=h._store.append
        def committed(*a,**kw):
            saved(*a,**kw)
            raise OSError('no acknowledgement')
        with patch.object(h._store,'append',side_effect=committed),self.assertRaises(OSError):
            h.save_context(config,**args)
        self.assertTrue(h.faulted)
        owner.close()
        h=self.open().open_history(self.a)
        with patch.object(h._store,'append',side_effect=AssertionError('no replay')):
            observation=h.inspect_context_save(config,**args)
            self.assertEqual(observation['save_status'],'confirmed')
            duplicate=h.save_context(config,**args)
            self.assertTrue(duplicate['receipt']['duplicate'])
            self.assertEqual(duplicate['receipt']['event_hash'],observation['receipt']['event_hash'])
            self.assertEqual(h.inspect()['total_events'],482)

    def test_callback_corruption_invalidates_snapshot_before_response_write(self):
        turn=self.submit();origin=turn.response_origin();before=self.h.inspect()['total_events']
        def corrupt():
            with closing(sqlite3.connect(self.h._store.path)) as db:
                db.execute('DROP TRIGGER immutable_update')
                db.execute('UPDATE events SET payload_hash=? WHERE seq=2',('0'*64,));db.commit()
        with self.assertRaises(ValueError):self.h.record_response('answer',origin,check=corrupt)
        with closing(sqlite3.connect(self.h._store.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM events').fetchone()[0],before)

    def test_reentrant_callback_result_is_fresh_and_never_appended_twice(self):
        turn=self.submit();origin=turn.response_origin();receipts=[]
        def append():receipts.append(self.h.record_response('answer',origin))
        result=self.h.record_response('answer',origin,check=append)
        self.assertTrue(result['duplicate']);self.assertEqual(result['event_hash'],receipts[0]['event_hash'])
        self.assertEqual(len([e for e in self.h.inspect()['entries'] if e['kind']=='chat_response_original']),1)

    def test_later_operation_rechecks_binding_and_close_callback_is_final(self):
        turn=self.submit();origin=turn.response_origin();self.h.record_response('answer',origin)
        marker=self.h.marker.read_bytes();bad=json.loads(marker);bad['scope']['chat_id']=self.b
        self.h.marker.write_text(json.dumps(bad))
        with self.assertRaises(ChatCatalogBlocked):self.h.record_response('answer',origin)
        self.h.marker.write_bytes(marker)
        with self.assertRaises(ChatCatalogBlocked):self.h.record_response('answer',origin,check=self.owner.close)

    def test_cancellation_and_close_in_callback_do_not_publish(self):
        def cancel():raise InterruptedError('cancelled')
        with self.assertRaises(InterruptedError):self.h.record_input(self.input['entry_id'],self.input['version'],check=cancel)
        self.assertEqual(self.h.inspect()['total_events'],1)
        with self.assertRaises(ChatCatalogBlocked):self.h.record_input(self.input['entry_id'],self.input['version'],check=self.owner.close)
        self.owner=self.open();self.h=self.owner.open_history(self.a);self.assertEqual(self.h.inspect()['total_events'],1)

    def test_lost_append_ack_reopens_exact_duplicate_without_requeue(self):
        original=self.h._store.append
        def lose(*args,**kwargs):original(*args,**kwargs);raise OSError('lost acknowledgement')
        with patch.object(self.h._store,'append',side_effect=lose):
            with self.assertRaises(OSError):self.record()
        with self.assertRaises(ChatCatalogBlocked):self.h.inspect()
        self.h.close();self.h=self.owner.open_history(self.a)
        self.assertTrue(self.record()['duplicate']);self.assertEqual(self.q.pending()['total'],1)

    def test_interrupted_header_publication_is_not_reinitialized(self):
        with patch('aurora_chat_history._publish_new',side_effect=OSError('interrupted marker')):
            with self.assertRaises(OSError):self.owner.open_history(self.b)
        root=Path(self.owner.inspect(self.b)['metadata']['slots']['history']['path']);before=(root/'transcript.sqlite3').read_bytes()
        with self.assertRaises(ChatCatalogBlocked):self.owner.open_history(self.b)
        self.assertEqual((root/'transcript.sqlite3').read_bytes(),before)

    def test_database_or_binding_missing_refuses_without_recreation(self):
        self.record();self.h.close();self.h._store.path.unlink()
        with self.assertRaises(FileNotFoundError):self.owner.open_history(self.a)
        self.assertFalse(self.h._store.path.exists())

    def test_foreign_database_and_marker_refuse(self):
        self.record();other=self.owner.open_history(self.b);other.close()
        marker=json.loads(other.marker.read_text());marker['scope']=deepcopy(self.h.scope);other.marker.write_text(json.dumps(marker))
        with self.assertRaises(ChatCatalogBlocked):self.owner.open_history(self.b)

    def test_corrupt_chain_and_foreign_event_fail_before_new_append(self):
        self.record();path=self.h._store.path
        with closing(sqlite3.connect(path)) as db:
            db.execute('DROP TRIGGER immutable_update');db.execute("UPDATE events SET payload_hash=? WHERE seq=2",('0'*64,))
            db.commit()
        with self.assertRaises(ValueError):self.h.inspect()
        with self.assertRaises(ValueError):self.record()
        with closing(sqlite3.connect(path)) as db:self.assertEqual(db.execute('SELECT count(*) FROM events').fetchone()[0],2)

    def test_catalog_closes_children_and_old_writer(self):
        writer=self.writer();other=self.owner.open_history(self.b)
        self.assertIs(self.owner.open_history(self.a),self.h)
        with self.assertRaises(ChatCatalogBlocked):ChatHistory(self.owner,self.a)
        self.owner.close();self.assertTrue(self.h.closed);self.assertTrue(other.closed)
        with self.assertRaises(ChatCatalogBlocked):self.h.inspect()
        # Existing TurnDelivery retains its diagnostics behavior after storage closes.
        turn=TurnDelivery(writer,[self.ident],route_intent=self.input['route_intent']);turn.emit('preparing')
        self.assertEqual(turn.receipt_errors,1)

    def test_foreign_valid_event_refuses_before_input_publication(self):
        self.h._store.append('foreign_chat','foreign_kind',{'text':'foreign'})
        with self.assertRaises(ValueError):self.h.inspect()
        with self.assertRaises(ValueError):self.record()

    def test_exact_event_capacity_and_byte_bounds_preserve_existing_originals(self):
        before=self.h.inspect()['head_hash']
        with patch('aurora_chat_history.MAX_BYTES',512):
            with self.assertRaises(ValueError):self.record()
        self.assertEqual(self.h.inspect()['head_hash'],before)
        self.assertEqual(self.h.inspect()['total_events'],1)

    def test_process_stopped_after_commit_reopens_duplicate_without_replay(self):
        import psutil,time
        self.owner.close();barrier=self.base/'committed'
        code="""import sys,time
from pathlib import Path
from aurora_chat_catalog import ChatCatalog
with ChatCatalog(sys.argv[1],legacy_root=sys.argv[2],allow_settings=True) as c:
 h=c.open_history(sys.argv[3]);q=c.open_inputs(sys.argv[3]);row=q.inspect()['entries'][0]
 original=h._store.append
 def append(*a,**kw):
  original(*a,**kw);Path(sys.argv[4]).write_text('committed')
  while True:time.sleep(.1)
 h._store.append=append
 h.record_input(row['entry_id'],row['version'])
"""
        p=subprocess.Popen([sys.executable,'-E','-X','utf8','-c',code,str(self.root),str(self.legacy),self.a,str(barrier)],
            cwd=Path(__file__).resolve().parents[1],stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.children.append(p);evidence=dict(pid=p.pid,created=psutil.Process(p.pid).create_time());OWNED.append(evidence)
        deadline=time.monotonic()+8
        while not barrier.exists() and p.poll() is None and time.monotonic()<deadline:time.sleep(.03)
        self.assertTrue(barrier.exists());p.terminate();p.communicate(timeout=5);evidence['exit_code']=p.returncode
        self.owner=self.open();self.h=self.owner.open_history(self.a);self.q=self.owner.open_inputs(self.a)
        row=self.q.inspect()['entries'][0];before=self.h.inspect()['head_hash']
        result=self.h.record_input(row['entry_id'],row['version'])
        self.assertTrue(result['duplicate']);self.assertEqual(self.h.inspect()['head_hash'],before)
        self.assertEqual(row['phase'],'held');self.assertEqual(self.q.pending()['total'],0)

    def test_fresh_process_retains_originals_and_uncertain_delivery_only(self):
        import psutil
        turn=self.submit();receipt=self.h.record_response('persisted response',turn.response_origin());self.owner.close()
        code="""import json,sys
from aurora_chat_catalog import ChatCatalog
with ChatCatalog(sys.argv[1],legacy_root=sys.argv[2],allow_settings=True) as c:
 h=c.open_history(sys.argv[3]);e=h.read(sys.argv[4],sys.argv[5]);q=c.open_inputs(sys.argv[3])
 print(json.dumps({'turn':h.inspect()['turns'][0],'content':e['payload']['row']['content'],'pending':q.pending()['total'],'phase':q.inspect()['entries'][0]['phase']}))
"""
        p=subprocess.Popen([sys.executable,'-E','-X','utf8','-c',code,str(self.root),str(self.legacy),self.a,receipt['event_id'],receipt['event_hash']],
            cwd=Path(__file__).resolve().parents[1],stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.children.append(p);evidence=dict(pid=p.pid,created=psutil.Process(p.pid).create_time());OWNED.append(evidence)
        out,err=p.communicate(timeout=10);evidence['exit_code']=p.returncode;self.assertEqual(p.returncode,0,err.decode())
        data=json.loads(out);self.assertEqual(data['content'],'persisted response');self.assertEqual(data['turn']['outcome'],'unresolved')
        self.assertEqual(data['pending'],0);self.assertEqual(data['phase'],'held')


if __name__=='__main__':unittest.main()
