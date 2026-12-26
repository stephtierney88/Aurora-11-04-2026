import copy
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aurora_transcript_store import TranscriptStore,MAX_EVENT_BYTES
from aurora_transcript_runtime import change_mode,publish,snapshot,safe_value
from aurora_conversation import ensure_message_ids


class TranscriptStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='aurora-transcript-unit-');self.addCleanup(self.temp.cleanup)
        self.store=TranscriptStore(Path(self.temp.name)/'journal')

    def test_restart_hash_chain_and_stable_duplicate_identity(self):
        first=self.store.append('conversation','baseline',{'text':'original'},event_id='stable-event')
        reopened=TranscriptStore(self.store.root)
        duplicate=reopened.append('conversation','baseline',{'text':'original'},event_id='stable-event')
        self.assertTrue(duplicate['duplicate']);self.assertEqual(first['event_hash'],duplicate['event_hash'])
        with self.assertRaises(ValueError):reopened.append('conversation','baseline',{'text':'other'},event_id='stable-event')
        reopened.append('conversation','mutation_intent',{'change':'pending'},operation_id='op1')
        self.assertEqual(reopened.verify('conversation')['unresolved_intents'],1)
        reopened.append('conversation','mutation_applied',{'applied':True},operation_id='op1')
        self.assertEqual(reopened.verify('conversation')['verified_events'],3)
        self.assertEqual(reopened.read('conversation')['unresolved_intents'],0)

    def test_concurrent_appends_serialize_without_duplicate_sequences(self):
        self.store.append('conversation','baseline',{})
        errors=[]
        def worker(number):
            try:
                for i in range(5):TranscriptStore(self.store.root).append('conversation','test',{'worker':number,'i':i})
            except Exception as error:errors.append(error)
        threads=[threading.Thread(target=worker,args=(i,)) for i in range(3)]
        for thread in threads:thread.start()
        for thread in threads:thread.join(5)
        self.assertFalse(any(t.is_alive() for t in threads));self.assertFalse(errors,errors)
        self.assertEqual(self.store.verify('conversation')['verified_events'],16)

    def test_cold_concurrent_writers_do_not_misclassify_schema(self):
        for attempt in range(6):
            store=TranscriptStore(Path(self.temp.name)/('cold-'+str(attempt)))
            barrier=threading.Barrier(4);errors=[]
            def writer(n):
                try:
                    barrier.wait(timeout=3);store.append('conversation','test',{'writer':n})
                except Exception as error:errors.append(error)
            threads=[threading.Thread(target=writer,args=(n,)) for n in range(4)]
            for thread in threads:thread.start()
            for thread in threads:thread.join(4)
            self.assertFalse(any(t.is_alive() for t in threads));self.assertFalse(errors,errors)
            self.assertEqual(store.verify('conversation')['verified_events'],4)

    def test_read_page_and_counts_share_a_snapshot(self):
        self.store.append('conversation','mutation_intent',{'pending':'one'},operation_id='op')
        original=json.loads;added=[]
        def complete_during_read(value,*a,**k):
            if not added:
                added.append(True);self.store.append('conversation','mutation_applied',{},operation_id='op')
            return original(value,*a,**k)
        with patch('aurora_transcript_store.json.loads',side_effect=complete_during_read):
            page=self.store.read('conversation')
        self.assertEqual(len(page['events']),1);self.assertEqual(page['total_events'],1)
        self.assertEqual(page['unresolved_intents'],1);self.assertIsNone(page['next_after'])
        self.assertEqual(self.store.read('conversation')['unresolved_intents'],0)

    def test_corrupt_file_is_refused_without_repair(self):
        self.store.root.mkdir();self.store.path.write_bytes(b'not a SQLite database\n'*256)
        before=self.store.path.read_bytes()
        with self.assertRaises(sqlite3.DatabaseError):self.store.append('conversation','baseline',{})
        with self.assertRaises(sqlite3.DatabaseError):self.store.read('conversation')
        self.assertEqual(self.store.path.read_bytes(),before)

    def test_storage_lock_timeout_is_bounded_and_atomic(self):
        self.store.append('conversation','baseline',{})
        with self.store.connection(write=True) as db:
            db.execute('BEGIN IMMEDIATE')
            with self.assertRaises(sqlite3.OperationalError):self.store.append('conversation','test',{})
            db.execute('ROLLBACK')
        self.assertEqual(self.store.verify('conversation')['verified_events'],1)

    def test_abrupt_process_exit_rolls_back_incomplete_transaction(self):
        self.store.append('conversation','baseline',{'durable':'yes'})
        script="import sqlite3,sys,os; d=sqlite3.connect(sys.argv[1]); d.execute('BEGIN IMMEDIATE'); d.execute(\"INSERT INTO events SELECT conversation_id,seq+1,'uncommitted',kind,operation_id,recorded_at,payload,payload_hash,previous_hash,event_hash FROM events LIMIT 1\"); os._exit(0)"
        result=subprocess.run([sys.executable,'-c',script,str(self.store.path)],timeout=8,capture_output=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(TranscriptStore(self.store.root).verify('conversation')['verified_events'],1)

    def test_separate_process_writers_share_sequences_and_duplicate_guard(self):
        script="""import sys,time
from pathlib import Path
from aurora_transcript_store import TranscriptStore
root,number=Path(sys.argv[1]),int(sys.argv[2])
deadline=time.monotonic()+5
while not (root.parent/'start').exists():
    assert time.monotonic()<deadline
    time.sleep(.01)
store=TranscriptStore(root)
store.append('conversation','baseline',{},event_id='shared-baseline')
for n in range(20):store.append('conversation','test',{'writer':number,'n':n})
"""
        processes=[]
        try:
            for n in range(2):
                processes.append(subprocess.Popen([sys.executable,'-c',script,str(self.store.root),str(n)],
                    stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)))
            (self.store.root.parent/'start').write_text('ready',encoding='utf-8')
            for process in processes:
                out,err=process.communicate(timeout=8)
                self.assertEqual(process.returncode,0,err.decode(errors='replace'))
        finally:
            for process in processes:
                if process.poll() is None:process.terminate()
                process.communicate(timeout=3)
        self.assertEqual(self.store.verify('conversation')['verified_events'],41)

    def test_immutable_rows_and_corruption_detection(self):
        self.store.append('conversation','baseline',{'text':'original'})
        with self.store.connection(write=True) as db:
            with self.assertRaises(sqlite3.IntegrityError):db.execute('DELETE FROM events')
            with self.assertRaises(sqlite3.IntegrityError):db.execute("UPDATE events SET payload='{}'")
            db.execute('DROP TRIGGER immutable_update');db.execute("UPDATE events SET payload='{}'")
        with self.assertRaises(ValueError):self.store.verify('conversation')

    def test_page_bounds_and_large_events_never_silently_truncate(self):
        for i in range(3):self.store.append('conversation','test',{'text':'x'*100,'i':i})
        first=self.store.read('conversation',limit=1)
        self.assertEqual(first['next_after'],1)
        self.assertEqual(self.store.read('conversation',after=1,limit=2)['next_after'],None)
        with self.assertRaises(ValueError):self.store.read('conversation',max_bytes=3)
        with self.assertRaises(ValueError):self.store.append('conversation','test',{'text':'x'*MAX_EVENT_BYTES})
        self.assertEqual(self.store.verify('conversation')['verified_events'],3)

    def test_wrong_database_is_not_claimed(self):
        self.store.root.mkdir()
        db=sqlite3.connect(self.store.path)
        try:db.execute('CREATE TABLE unrelated (id INTEGER)');db.commit()
        finally:db.close()
        with self.assertRaisesRegex(ValueError,'Not an Aurora'):self.store.append('conversation','test',{})

    def test_real_sqlite_capacity_failure_is_atomic(self):
        bounded=TranscriptStore(self.store.root,max_bytes=65536)
        bounded.append('conversation','baseline',{})
        with self.assertRaises(sqlite3.OperationalError):bounded.append('conversation','test',{'text':'x'*100000})
        self.assertEqual(bounded.verify('conversation')['verified_events'],1)

    def test_verification_has_explicit_bound_and_frozen_head(self):
        self.store.append('conversation','baseline',{'frozen':'first'})
        self.store.append('conversation','test',{'frozen':'second'})
        with self.assertRaisesRegex(ValueError,'event bound'):self.store.verify('conversation',max_events=1)
        from aurora_transcript_store import digest
        added=[]
        def append_during_verify(value):
            if value=={'frozen':'first'} and not added:
                added.append(True)
                self.store.append('conversation','test',{'later':True})
            return digest(value)
        with patch('aurora_transcript_store.digest',side_effect=append_during_verify):
            self.assertEqual(self.store.verify('conversation')['verified_events'],2)
        self.assertEqual(self.store.verify('conversation')['verified_events'],3)


class TranscriptRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='aurora-transcript-runtime-');self.addCleanup(self.temp.cleanup)
        self.history=[dict(message_id='one',role='user',content={'type':'text','text':'original'},Exemption='None')]
        self.runtime=SimpleNamespace(script_directory=self.temp.name,TRANSCRIPT_MODE='legacy',TRANSCRIPT_RECORDER=None,
            HISTORY_LOCK=threading.RLock(),get_chat_history_store=lambda:self.history,ensure_message_ids=ensure_message_ids,
            current_history_actor=lambda:'model:fixture',runtime_state={})

    def events(self):
        recorder=self.runtime.TRANSCRIPT_RECORDER
        return recorder.store.read(recorder.conversation_id)['events']

    def test_legacy_does_no_io_and_keeps_list_identity(self):
        identity=id(self.history);publish(self.runtime,[], 'clear')
        self.assertEqual(self.history,[]);self.assertEqual(id(self.history),identity)
        self.assertFalse((Path(self.temp.name)/'aurora_transcripts').exists())

    def test_full_text_edit_delete_and_original_lineage(self):
        change_mode(self.runtime,'full_text')
        edited=copy.deepcopy(self.history);edited[0]['content']['text']='edited'
        publish(self.runtime,edited,'EDIT_MSGS',actor='operator')
        publish(self.runtime,[],'DELETE_MSG',actor='model:fixture')
        events=self.events()
        self.assertEqual([e['kind'] for e in events],['baseline','mutation_intent','mutation_applied','mutation_intent','mutation_applied'])
        self.assertEqual(events[1]['payload']['edited'][0]['before']['content']['text'],'original')
        self.assertEqual(events[3]['payload']['removed'][0]['content']['text'],'edited')
        self.assertEqual(events[3]['payload']['actor'],'model:fixture')
        self.assertTrue(all('+' in e['recorded_at'] for e in events))

    def test_metadata_stores_no_body_but_preserves_identity_and_change(self):
        change_mode(self.runtime,'metadata')
        edited=copy.deepcopy(self.history);edited[0]['content']['text']='private replacement text'
        publish(self.runtime,edited,'EDIT_MSGS')
        serialized=json.dumps(self.events())
        self.assertNotIn('private replacement text',serialized)
        self.assertEqual(self.events()[1]['payload']['edited'][0]['message_id'],'one')
        self.assertFalse(self.events()[0]['payload']['entries'][0]['body_stored'])

    def test_images_and_credentials_are_not_copied(self):
        secret='configured-private-key-fixture'
        with patch.dict(os.environ,{'OPENAI_API_KEY':secret}):change_mode(self.runtime,'full_text')
        rows=[dict(message_id='image',content={'type':'image','data':'PIXEL_BYTES_FIXTURE','detail':'high'}),
              dict(message_id='text',content={'type':'text','text':secret+' AUTHORIZE_OPERATOR(my-secret)'}),
              dict(message_id='creds',api_key='synthetic-test-key')]
        publish(self.runtime,rows,'history_append')
        serialized=json.dumps(self.events())
        for forbidden in (secret,'PIXEL_BYTES_FIXTURE','my-secret','synthetic-test-key'):self.assertNotIn(forbidden,serialized)
        self.assertIn('pixels_stored',serialized)

    def test_fault_before_intent_preserves_history_and_blocks_further_writes(self):
        change_mode(self.runtime,'full_text');before=copy.deepcopy(self.history)
        with patch.object(self.runtime.TRANSCRIPT_RECORDER.store,'append',side_effect=OSError('disk full')):
            with self.assertRaises(OSError):publish(self.runtime,[],'clear')
        self.assertEqual(self.history,before);self.assertEqual(snapshot(self.runtime)['status'],'faulted')
        with self.assertRaises(RuntimeError):publish(self.runtime,[],'clear')
        change_mode(self.runtime,'legacy');publish(self.runtime,[],'clear')
        self.assertEqual(self.history,[])

    def test_completion_failure_is_uncertain_and_never_claims_rollback(self):
        change_mode(self.runtime,'full_text');store=self.runtime.TRANSCRIPT_RECORDER.store;append=store.append
        def fail(cid,kind,*args,**kwargs):
            if kind=='mutation_applied':raise OSError('completion unavailable')
            return append(cid,kind,*args,**kwargs)
        with patch.object(store,'append',side_effect=fail):result=publish(self.runtime,[],'clear')
        self.assertEqual(self.history,[]);self.assertEqual(result['status'],'applied_recording_uncertain')
        self.assertEqual(store.read(self.runtime.TRANSCRIPT_RECORDER.conversation_id)['unresolved_intents'],1)

    def test_cancellation_after_intent_records_abort(self):
        change_mode(self.runtime,'full_text');calls=[]
        def check():
            calls.append(1)
            if len(calls)==2:raise RuntimeError('cancelled')
        with self.assertRaises(RuntimeError):publish(self.runtime,[],'clear',check=check)
        self.assertEqual(len(self.history),1);self.assertEqual(self.events()[-1]['kind'],'mutation_aborted')

    def test_off_periods_start_new_boundary_and_never_restore(self):
        change_mode(self.runtime,'full_text');first=self.runtime.TRANSCRIPT_RECORDER.conversation_id
        change_mode(self.runtime,'legacy');self.history.clear();change_mode(self.runtime,'metadata')
        self.assertNotEqual(self.runtime.TRANSCRIPT_RECORDER.conversation_id,first)
        self.assertEqual(self.history,[])
        self.assertEqual(self.events()[0]['payload']['parent_conversation_id'],first)
        self.assertIn('unknown',self.events()[0]['payload']['coverage'])

    def test_out_of_band_change_is_explicit_gap_not_invented_events(self):
        change_mode(self.runtime,'full_text');self.history[0]['content']['text']='unobserved raw shell edit'
        publish(self.runtime,[],'clear')
        self.assertEqual(snapshot(self.runtime)['gaps_observed'],1)
        self.assertEqual(self.events()[1]['payload']['reason'],'unobserved_history_change')

    def test_noop_does_not_append_mutation_or_change_ids(self):
        change_mode(self.runtime,'full_text');publish(self.runtime,list(self.history),'nothing')
        self.assertEqual(len(self.events()),1)

    def test_retained_order_changes_are_events(self):
        self.history.append(dict(message_id='two',role='assistant',content={'type':'text','text':'answer'}))
        change_mode(self.runtime,'full_text');publish(self.runtime,list(reversed(self.history)),'reorder')
        intent=self.events()[1]['payload']
        self.assertEqual(intent['before_order'],['one','two']);self.assertEqual(intent['after_order'],['two','one'])


if __name__=='__main__':unittest.main()
