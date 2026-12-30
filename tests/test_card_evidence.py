"""Historical card proof uses real publication/journal code in owned offline roots."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import aurora_card_evidence as evidence
import aurora_card_projection as projection
from aurora_control_plane import MutationAdmissionJournal
from aurora_message_card_reads import inspect_or_read
from aurora_runtime_work import WorkCancelled
from aurora_task_continuation import TaskContinuation
import tests.test_message_card_publication as fixtures


class CardEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.CardPublicationTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.f.rows[0]['pinned'] = False
        self.f.origin()

    def publish_response(self, *, status='processed', held=0):
        f = self.f
        with f.controller.response_command_scope(f.delivery):
            f.controller.record_command_admission(f.entry())
            f.controller.record_command_admission(f.entry('child',parent_command_batch_id='batch1'))
            f.controller.record_command(dict(f.receipt(), status=status))
            f.controller.record_command(f.receipt('child'))
            if held:
                f.controller.record_response_proposals(f.task_id,f.request_id,'proposal-'+'b'*32,
                    dict(executed_count=1,held_count=held,rejected_count=0,suppressed_count=0,
                         held_commands=[dict(pending_id='held-one')]))
        frozen = f.freeze('response_commands')
        self.options = f.options(frozen)
        result = f.publish(self.options)
        return result

    def restarted(self):
        self.f.rt.TASK_CONTINUATION = TaskContinuation()
        self.f.journal = MutationAdmissionJournal(self.f.root,session_id='new-session')

    def project(self, policy='current_or_frozen', reader=None):
        f=self.f;row=f.rows[0]
        options=dict(mode='selected',items=[dict(message_id=row['message_id'],
            revision=inspect_or_read(f.rows,[row['message_id']])['revision'],view='summary')])
        if policy is not None:options['completion_evidence']=policy
        reader=reader or evidence.FrozenCompletionReader(f.rt)
        return projection.project_request([dict(role='assistant',content=row['content']['text'])],
            {0:dict(component='history',message_id=row['message_id'])},f.rows,json.dumps(options),
            completion=lambda row:projection.response_completion(f.rt,row),frozen_completion=reader.read)

    def fingerprint_files(self):
        return {str(p.relative_to(self.f.root)):p.read_bytes() for p in self.f.root.rglob('*') if p.is_file()}

    def test_verified_children_survive_task_change_without_replay(self):
        self.assertTrue(self.publish_response()['success']);self.restarted()
        before=self.fingerprint_files();row=deepcopy(self.f.rows);task=self.f.rt.TASK_CONTINUATION.snapshot()
        out,labels,audit=self.project()
        proof=audit['rows'][0]['completion_evidence']
        self.assertEqual(proof['source'],'frozen_publication');self.assertEqual(proof['verified_links'],1)
        self.assertFalse(proof['task_restored']);self.assertFalse(proof['replay_attempted'])
        self.assertEqual(proof['task_completion'],'not_established')
        self.assertEqual(labels[0]['card_completion_source'],'frozen_publication')
        self.assertIn(self.f.rows[0]['summary'],out[0]['content'])
        self.assertEqual(self.fingerprint_files(),before);self.assertEqual(self.f.rows,row)
        self.assertEqual(self.f.rt.TASK_CONTINUATION.snapshot(),task)

    def test_default_current_task_path_still_rejects_missing_ledger(self):
        self.publish_response();self.restarted()
        for policy in (None,'current_task'):
            with self.subTest(policy=policy),self.assertRaisesRegex(ValueError,'unresolved'):
                self.project(policy)

    def test_current_complete_evidence_never_reads_frozen_files(self):
        self.publish_response()
        reader=SimpleNamespace(read=lambda _:self.fail('Unexpected disk evidence read'))
        _,_,audit=self.project(reader=reader)
        self.assertEqual(audit['rows'][0]['completion_evidence']['source'],'current_task')

    def test_current_incomplete_evidence_cannot_be_overridden_by_old_success(self):
        self.publish_response();self.f.controller._accounting['capacity_exceeded']=True
        reader=SimpleNamespace(read=lambda _:self.fail('Old evidence overrode current uncertainty'))
        with self.assertRaisesRegex(ValueError,'unresolved'):self.project(reader=reader)

    def test_new_task_in_same_controller_can_use_verified_prior_publication(self):
        self.publish_response()
        self.f.controller.stop('fixture task ended')
        self.assertTrue(self.f.controller.reserve(max_turns=20,max_seconds=120,operator_input=True))
        self.assertNotEqual(self.f.controller.snapshot()['task_id'],self.f.task_id)
        self.assertEqual(self.project()[2]['rows'][0]['completion_evidence']['source'],'frozen_publication')

    def test_preference_only_publication_follows_verified_predecessor(self):
        self.publish_response()
        f=self.f
        result=f.publish(f.options(f.freeze('message'),dict(preferred_view='description'),identity='view-two'))
        self.assertTrue(result['success']);self.restarted()
        proof=self.project()[2]['rows'][0]['completion_evidence']
        self.assertEqual(proof['verified_links'],2)
        self.assertNotEqual(proof['publication_record_id'],proof['completion_record_id'])

    def test_missing_predecessor_ack_rejects_latest_valid_publication(self):
        self.publish_response();f=self.f
        self.assertTrue(f.publish(f.options(f.freeze('message'),dict(preferred_view='description'),identity='view-two'))['success'])
        self.restarted()
        f.journal._entries[('aurora-message-card','pub-one')]['terminal_receipt']=None
        with self.assertRaisesRegex(ValueError,'uncertain'):self.project()

    def test_protection_cannot_be_bypassed_by_frozen_evidence(self):
        self.publish_response();self.restarted();self.f.rows[0]['pinned']=True
        reader=SimpleNamespace(read=lambda _:self.fail('Protected row must not read frozen evidence'))
        with self.assertRaisesRegex(ValueError,'protected'):self.project(reader=reader)

    def test_message_scope_alone_is_not_command_evidence(self):
        self.f.publish(self.f.options(self.f.freeze('message')));self.restarted()
        with self.assertRaises(ValueError):self.project()

    def test_lineage_is_bounded_without_losing_sources(self):
        self.publish_response();f=self.f
        for i in range(7):
            self.assertTrue(f.publish(f.options(f.freeze('message'),{'preferred_view':'summary'},identity=f'view-{i}'))['success'])
        self.restarted();self.assertEqual(self.project()[2]['rows'][0]['completion_evidence']['verified_links'],8)
        self.assertTrue(f.publish(f.options(f.freeze('message'),{'preferred_view':'summary'},identity='view-8'))['success'])
        before=self.fingerprint_files()
        with self.assertRaisesRegex(ValueError,'eight links'):self.project()
        self.assertEqual(self.fingerprint_files(),before)

    def test_failed_and_held_historical_commands_still_reject(self):
        self.publish_response(status='failed');self.restarted()
        with self.assertRaisesRegex(ValueError,'unresolved'):self.project()

    def test_held_historical_proposals_still_reject(self):
        self.publish_response(held=1);self.restarted()
        with self.assertRaisesRegex(ValueError,'unresolved'):self.project()

    def test_intent_without_terminal_ack_stays_uncertain_and_duplicate_protected(self):
        with patch.object(self.f.journal,'record_terminal',side_effect=OSError('fixture lost ack')):
            result=self.publish_response()
        self.assertEqual(result['effect_status'],'uncertain');self.restarted()
        before=deepcopy(self.f.rows)
        with self.assertRaisesRegex(ValueError,'uncertain'):self.project()
        duplicate=self.f.publish(self.options)
        self.assertEqual(duplicate['reason'],'duplicate_uncertain')
        self.assertFalse(duplicate['replay_attempted']);self.assertEqual(self.f.rows,before)

    def test_failed_publication_with_applied_row_does_not_authorize_projection(self):
        def uncertain(proposed,*args,**kwargs):
            self.f.rows[:]=proposed
            return dict(status='applied_recording_uncertain')
        self.f.rt.publish_chat_history=uncertain
        self.assertFalse(self.publish_response()['success']);self.restarted()
        with self.assertRaisesRegex(ValueError,'uncertain'):self.project()

    def test_acknowledged_duplicate_stays_historical_no_mutation(self):
        self.publish_response();self.restarted()
        before=self.fingerprint_files()
        self.project();duplicate=self.f.publish(self.options)
        self.assertTrue(duplicate['duplicate_suppressed']);self.assertFalse(duplicate['current_state_revalidated'])
        self.assertEqual(self.fingerprint_files(),before)

    def test_missing_corrupt_or_oversized_files_reject_and_are_preserved(self):
        self.publish_response();self.restarted();root=self.f.root/'aurora_message_cards'
        for key in ('record_id','freeze_id'):
            path=root/(self.f.rows[0]['card_publication'][key]+'.json');raw=path.read_bytes()
            for content in (None,b'{}',b'x'*(evidence.publication.MAX_RECORD_BYTES+1)):
                with self.subTest(key=key,size=None if content is None else len(content)):
                    if content is None:path.unlink()
                    else:path.write_bytes(content)
                    with self.assertRaises(ValueError):self.project()
                    self.assertEqual(path.read_bytes() if path.exists() else None,content)
                    path.write_bytes(raw)

    def test_no_roots_or_admissions_created_by_missing_read(self):
        self.f.rows[0]['summary']='Some summary'
        self.restarted();before=self.fingerprint_files()
        with self.assertRaises(ValueError):self.project()
        self.assertEqual(before,self.fingerprint_files())

    def test_current_metadata_and_other_properties_must_match_publication(self):
        self.publish_response();self.restarted()
        original=deepcopy(self.f.rows[0])
        for key,value in [('summary','A newer unacknowledged summary'),('importance',9),('timestamp','changed')]:
            with self.subTest(key=key):
                self.f.rows[0][key]=value
                with self.assertRaisesRegex(ValueError,'differs'):self.project()
                self.f.rows[0]=deepcopy(original)

    def test_admission_and_terminal_identity_mismatch_rejects(self):
        self.publish_response();self.restarted()
        entry=self.f.journal._entries[('aurora-message-card','pub-one')];original=deepcopy(entry)
        for section,key,value in [('terminal_receipt','command_digest','wrong'),('admission','admission_id','wrong'),
                                  ('terminal_receipt','request_id','other'),('terminal_receipt','status','failed')]:
            with self.subTest(key=key):
                entry[section][key]=value
                with self.assertRaisesRegex(ValueError,'receipt'):self.project()
                entry.clear();entry.update(deepcopy(original))

    def test_exact_after_revision_and_receipt_record_are_required(self):
        self.publish_response();self.restarted()
        result=self.f.journal._entries[('aurora-message-card','pub-one')]['terminal_receipt']['card_result']
        for key in ('after_revision','record_id','freeze_id','before_revision'):
            with self.subTest(key=key):
                saved=result[key];result[key]='wrong'
                with self.assertRaisesRegex(ValueError,'exact retained'):self.project()
                result[key]=saved

    def test_read_budget_and_cancellation_do_not_change_files(self):
        self.publish_response();self.restarted();before=self.fingerprint_files()
        with patch.object(evidence,'MAX_EVIDENCE_BYTES',1):
            with self.assertRaises(ValueError):self.project()
        def cancel():raise WorkCancelled('fixture cancellation')
        with self.assertRaises(WorkCancelled):self.project(reader=evidence.FrozenCompletionReader(self.f.rt,check=cancel))
        self.assertEqual(self.fingerprint_files(),before)

    def test_cache_is_request_scoped_and_no_file_is_read_twice(self):
        self.publish_response();self.restarted();reader=evidence.FrozenCompletionReader(self.f.rt)
        self.project(reader=reader);size=reader.bytes_read;self.project(reader=reader)
        self.assertEqual(reader.bytes_read,size)
        self.assertEqual(len(reader.records),2)

    def test_cancellation_at_each_read_boundary_preserves_every_file(self):
        self.publish_response();self.restarted();calls=[]
        reader=evidence.FrozenCompletionReader(self.f.rt,check=lambda:calls.append(True))
        self.project(reader=reader);boundaries=len(calls);before=self.fingerprint_files()
        self.assertGreater(boundaries,5)
        for cancel_at in range(1,boundaries+1):
            calls=[]
            def cancel():
                calls.append(True)
                if len(calls)==cancel_at:raise WorkCancelled('fixture cancellation')
            with self.subTest(cancel_at=cancel_at),self.assertRaises(WorkCancelled):
                self.project(reader=evidence.FrozenCompletionReader(self.f.rt,check=cancel))
            self.assertEqual(self.fingerprint_files(),before)

    def test_inspect_entry_is_detached_and_does_not_reserve(self):
        self.assertIsNone(self.f.journal.inspect_entry(client_id='aurora-message-card',request_id='absent'))
        self.publish_response();before=self.f.journal.summary()
        entry=self.f.journal.inspect_entry(client_id='aurora-message-card',request_id='pub-one')
        entry['terminal_receipt']['card_result']['success']=False
        self.assertTrue(self.f.journal.inspect_entry(client_id='aurora-message-card',request_id='pub-one')['terminal_receipt']['card_result']['success'])
        self.assertEqual(self.f.journal.summary(),before)

    def test_fresh_process_reads_proof_but_does_not_restore_task_or_replay(self):
        self.publish_response();f=self.f
        (f.root/'retained-fixture.json').write_text(json.dumps(f.rows),encoding='utf-8')
        code=r'''
import json,sys
from pathlib import Path
from types import SimpleNamespace as NS
from aurora_control_plane import MutationAdmissionJournal
from aurora_task_continuation import TaskContinuation
from aurora_card_evidence import FrozenCompletionReader
from aurora_card_projection import project_request,response_completion
from aurora_message_card_reads import inspect_or_read
root=Path(sys.argv[1]);rows=json.loads((root/'retained-fixture.json').read_text(encoding='utf-8'))
journal=MutationAdmissionJournal(root,session_id='child-restart')
rt=NS(script_directory=str(root),TASK_CONTINUATION=TaskContinuation(),get_mutation_admission_journal=lambda:journal)
row=rows[0];before=journal.summary()
options=dict(mode='selected',completion_evidence='current_or_frozen',items=[dict(message_id=row['message_id'],revision=inspect_or_read(rows,[row['message_id']])['revision'],view='summary')])
out,labels,audit=project_request([dict(role='assistant',content=row['content']['text'])],{0:dict(component='history',message_id=row['message_id'])},rows,json.dumps(options),completion=lambda r:response_completion(rt,r),frozen_completion=FrozenCompletionReader(rt).read)
assert journal.summary()==before
assert not rt.TASK_CONTINUATION.snapshot().get('task_id')
assert audit['rows'][0]['completion_evidence']['source']=='frozen_publication'
print(json.dumps(dict(status='passed',evidence=audit['rows'][0]['completion_evidence'],active_task_restored=False)))
'''
        before=self.fingerprint_files()
        with (f.root/'restart-output.log').open('w',encoding='utf-8') as log:
            process=subprocess.Popen([sys.executable,'-X','utf8','-c',code,str(f.root)],stdout=log,stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            owner=dict(pid=process.pid,started_at_epoch=time.time(),root=str(f.root))
            (f.root/'owner.json').write_text(json.dumps(owner),encoding='utf-8')
            try:result=process.wait(timeout=25)
            finally:
                if process.poll() is None:process.terminate();process.wait(timeout=5)
        output=(f.root/'restart-output.log').read_text(encoding='utf-8')
        self.assertEqual(result,0,output);self.assertEqual(json.loads(output)['status'],'passed')
        after=self.fingerprint_files()
        for name,value in before.items():self.assertEqual(after[name],value)


if __name__=='__main__':unittest.main()
