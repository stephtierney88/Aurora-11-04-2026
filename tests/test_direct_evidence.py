"""Synthetic memory/file/process evidence; no executor, provider or native input."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aurora_control_plane import MutationAdmissionJournal
from aurora_direct_contract import DirectOutputBudget, PreparedDirectRequest, prepare_direct_request
from aurora_direct_evidence import (direct_evidence_identity, direct_output_evidence,
                                    evaluate_direct_evidence)
from aurora_runtime_work import CancellationDomain, WorkCancelled
from tests.test_direct_contract import binding, request, wire


class SyntheticAdapter:
    """In-memory bytes/effects only; deterministic send/effect/ack fault boundaries."""
    def __init__(self):
        self.files={'notes/input.txt':b'synthetic file data'}
        self.effects=[]
        self.process=dict(pid=4242,started_at_epoch=1700000000.25)

    def run(self, plan):
        value=json.loads(plan.wire);r=value['request'];p=r['payload'];op=r['operation']
        result=dict(direct_evidence_identity(plan),output=None)
        if op=='read_file':
            content=self.files[p['path']];piece=content[p['offset']:p['offset']+p['limit']]
            result.update(kind='file_read',details=dict(target=value['target'],source_sha256=hashlib.sha256(content).hexdigest(),
                source_bytes=len(content),offset=p['offset'],read_bytes=len(piece),content_sha256=hashlib.sha256(piece).hexdigest()))
        elif op=='write_file':
            before=self.files.get(p['path']);after=p['text'].encode('utf-8')
            before_hash='absent' if before is None else hashlib.sha256(before).hexdigest()
            if before_hash!=p['expected_sha256']:
                return dict(result,kind='not_started',details=dict(reason='precondition_failed'))
            self.files[p['path']]=after;self.effects.append(('write',p['path']))
            result.update(kind='file_written',details=dict(target=value['target'],before_sha256=before_hash,
                after_sha256=hashlib.sha256(after).hexdigest(),written_bytes=len(after)))
        else:
            self.effects.append(('process',p['executable_id']))
            output=DirectOutputBudget(p['max_output_bytes']);output.feed('stdout',b'synthetic output')
            result.update(kind='process_exited',output=direct_output_evidence(output),details=dict(process=deepcopy(self.process),
                exit_code=0,stdout_eof=True,stderr_eof=True,cleanup_complete=True))
        return result


class EvidenceFixture:
    def setUp(self):
        self.adapter=SyntheticAdapter();self.policy=binding()

    def plan(self, op='write_file', **payload):
        r=request(op);r['payload'].update(payload)
        if op=='read_file':r['payload']['expected_sha256']=hashlib.sha256(self.adapter.files['notes/input.txt']).hexdigest()
        return prepare_direct_request(wire(r),binding_raw=wire(self.policy))

    def evaluate(self, plan, evidence=None, **options):
        if evidence is None:evidence=self.adapter.run(plan)
        defaults=dict(current_binding_raw=wire(self.policy),dispatch_state='sent')
        if json.loads(plan.wire)['request']['operation']=='run_process':defaults['owned_process']=self.adapter.process
        defaults.update(options)
        return evaluate_direct_evidence(plan,wire(evidence),**defaults)

    def stopped(self,plan,kind='not_started',reason='cancelled'):
        return dict(direct_evidence_identity(plan),kind=kind,details=dict(reason=reason),output=None)


class DirectEvidenceTests(EvidenceFixture,unittest.TestCase):
    def test_read_write_and_process_completion_have_distinct_meanings(self):
        for op,status,effect in [('read_file','file_read','read_observed'),('write_file','file_written','write_observed'),
                                 ('run_process','process_exited','unknown')]:
            with self.subTest(op=op):
                result=self.evaluate(self.plan(op))
                self.assertEqual(result['status'],status);self.assertEqual(result['effects'],effect)
                self.assertTrue(result['terminal_eligible']);self.assertIsNone(result['task_success'])
                self.assertFalse(result['durable_completion']);self.assertFalse(result['replay_permitted'])

    def test_cancel_before_send_is_not_dispatched_and_has_no_effect(self):
        for reason in ('cancelled','timeout'):
            plan=self.plan();proof=self.stopped(plan,reason=reason)
            result=self.evaluate(plan,proof,dispatch_state='not_sent',cancellation=reason)
            self.assertEqual(result['status'],'not_dispatched');self.assertTrue(result['terminal_eligible'])
            self.assertEqual(result['effects'],'none');self.assertEqual(self.adapter.effects,[])

    def test_not_started_claim_after_send_does_not_clear_uncertainty(self):
        plan=self.plan();proof=self.stopped(plan)
        for boundary in ('sent','unknown'):
            result=self.evaluate(plan,proof,dispatch_state=boundary)
            self.assertFalse(result['terminal_eligible']);self.assertEqual(result['effects'],'unknown')

    def test_completion_cannot_override_owner_no_send_boundary(self):
        plan=self.plan();result=self.evaluate(plan,dispatch_state='not_sent')
        self.assertFalse(result['terminal_eligible']);self.assertEqual(result['effects'],'write_observed')

    def test_existing_cancellation_domain_rejects_late_success(self):
        domain=CancellationDomain();token=domain.token();plan=self.plan();proof=self.adapter.run(plan)
        domain.cancel('operator cancelled')
        with self.assertRaises(WorkCancelled):token.check()
        result=self.evaluate(plan,proof,cancellation='cancelled' if token.event.is_set() else None)
        self.assertEqual(result['reason'],'cancelled_after_send');self.assertFalse(result['terminal_eligible'])
        self.assertEqual(result['effects'],'write_observed');self.assertEqual(len(self.adapter.effects),1)

    def test_timeout_after_process_exit_does_not_claim_undo(self):
        plan=self.plan('run_process');result=self.evaluate(plan,cancellation='timeout')
        self.assertEqual(result['reason'],'timeout_after_send');self.assertFalse(result['terminal_eligible'])
        self.assertEqual(result['observed_details']['exit_code'],0);self.assertEqual(result['effects'],'unknown')

    def test_changed_owner_epoch_or_policy_keeps_completion_historical(self):
        plan=self.plan();proof=self.adapter.run(plan)
        for key,val in [('epoch','epoch-new'),('revision',2),('mode','off'),('workspace_id','other')]:
            current=deepcopy(self.policy);current[key]=val
            result=self.evaluate(plan,proof,current_binding_raw=wire(current))
            self.assertFalse(result['owner_current']);self.assertFalse(result['terminal_eligible'])
            self.assertEqual(result['reason'],'owner_or_policy_changed')

    def test_uncorrelated_and_forged_intent_cannot_publish(self):
        plan=self.plan();proof=self.adapter.run(plan)
        for key,val in [('intent_sha256','b'*64),('request_id','other'),('job_id','other'),('binding_revision',True),
                        ('operation','read_file'),('correlation',dict(proof['correlation'],epoch='other'))]:
            bad=deepcopy(proof);bad[key]=val
            with self.assertRaises(ValueError):self.evaluate(plan,bad)
        value=json.loads(plan.wire);value['target']='forged'
        with self.assertRaises(ValueError):self.evaluate(PreparedDirectRequest(wire(value)),proof)

    def test_file_precondition_and_hash_mismatch_reject(self):
        plan=self.plan();proof=self.adapter.run(plan)
        for key,val in [('target','other'),('before_sha256','f'*64),('after_sha256','e'*64),('written_bytes',True),('written_bytes',999)]:
            bad=deepcopy(proof);bad['details'][key]=val
            with self.assertRaises(ValueError):self.evaluate(plan,bad)
        # A genuine pre-send precondition rejection is terminal without a write.
        plan=self.plan(expected_sha256='a'*64);proof=self.adapter.run(plan)
        result=self.evaluate(plan,proof,dispatch_state='not_sent')
        self.assertEqual(result['reason'],'precondition_failed');self.assertTrue(result['terminal_eligible'])

    def test_read_coverage_is_exact_including_empty_eof(self):
        plan=self.plan('read_file',offset=100);result=self.evaluate(plan)
        self.assertEqual(result['observed_details']['read_bytes'],0)
        proof=self.adapter.run(plan);proof['details']['source_bytes']=0
        with self.assertRaises(ValueError):self.evaluate(plan,proof)
        proof=self.adapter.run(plan);proof['details']['content_sha256']='c'*64
        with self.assertRaises(ValueError):self.evaluate(plan,proof)
        plan=self.plan('read_file',offset=2,limit=3);proof=self.adapter.run(plan)
        for key,val in [('offset',3),('read_bytes',4),('source_bytes',True),('source_sha256','f'*64)]:
            bad=deepcopy(proof);bad['details'][key]=val
            with self.assertRaises(ValueError):self.evaluate(plan,bad)

    def test_process_creation_identity_and_exit_code_not_task_success(self):
        plan=self.plan('run_process');proof=self.adapter.run(plan)
        for owner in (None,dict(self.adapter.process,pid=4243),dict(self.adapter.process,started_at_epoch=1700000001.25)):
            with self.assertRaises(ValueError):self.evaluate(plan,proof,owned_process=owner)
        for code in (0,1,-9,2**32-1):
            proof['details']['exit_code']=code;result=self.evaluate(plan,proof)
            self.assertTrue(result['terminal_eligible']);self.assertIsNone(result['task_success'])
        proof['details']['exit_code']=True
        with self.assertRaises(ValueError):self.evaluate(plan,proof)

    def test_cleanup_unknown_blocks_terminal_but_eof_loss_is_explicit(self):
        plan=self.plan('run_process');proof=self.adapter.run(plan)
        proof['details']['cleanup_complete']=False
        self.assertEqual(self.evaluate(plan,proof)['reason'],'owned_process_cleanup_unconfirmed')
        proof['details']['cleanup_complete']=True;proof['details']['stderr_eof']=False
        result=self.evaluate(plan,proof)
        self.assertTrue(result['terminal_eligible']);self.assertFalse(result['output_capture_complete'])
        self.assertFalse(result['output_retention_complete']);self.assertIsNone(result['task_success'])

    def test_output_omissions_and_metadata_do_not_leak_content(self):
        plan=self.plan('run_process',max_output_bytes=4);result=self.evaluate(plan)
        self.assertTrue(result['output_capture_complete']);self.assertFalse(result['output_retention_complete'])
        self.assertNotIn('synthetic output',json.dumps(result));self.assertNotIn('prefix_base64',json.dumps(result))
        self.assertGreater(result['output']['streams']['stdout']['omitted_bytes'],0)

    def test_output_count_limit_hash_and_schema_mismatches_reject(self):
        plan=self.plan('run_process');proof=self.adapter.run(plan)
        for key,val in [('observed_bytes',-1),('retained_bytes',999),('omitted_bytes',1),('observed_sha256','bad')]:
            bad=deepcopy(proof);bad['output']['streams']['stdout'][key]=val
            with self.assertRaises(ValueError):self.evaluate(plan,bad)
        bad=deepcopy(proof);bad['output']['limit']=257
        with self.assertRaises(ValueError):self.evaluate(plan,bad)
        bad=deepcopy(proof);bad['output']['streams']['stderr']['observed_sha256']='f'*64
        with self.assertRaises(ValueError):self.evaluate(plan,bad)
        bad=deepcopy(proof);bad['output']['streams']['stdout']['prefix_base64']='eA=='
        with self.assertRaises(ValueError):self.evaluate(plan,bad)
        bad=deepcopy(proof);row=bad['output']['streams']['stdout']
        row['retained_bytes']-=1;row['omitted_bytes']+=1
        with self.assertRaises(ValueError):self.evaluate(plan,bad)

    def test_interrupted_unknown_are_never_terminal_or_output_complete(self):
        plan=self.plan('run_process');output=DirectOutputBudget(256);output.feed('stdout',b'partial')
        for kind in ('interrupted','unknown'):
            proof=self.stopped(plan,kind,'lost_ack');proof['output']=direct_output_evidence(output)
            result=self.evaluate(plan,proof)
            self.assertFalse(result['terminal_eligible']);self.assertFalse(result['output_retention_complete'])
            self.assertIsNone(result['output_capture_complete'])

    def test_malformed_flags_reason_and_wrong_operation_reject(self):
        plan=self.plan('run_process');proof=self.adapter.run(plan)
        for field in ('stdout_eof','stderr_eof','cleanup_complete'):
            bad=deepcopy(proof);bad['details'][field]=1
            with self.assertRaises(ValueError):self.evaluate(plan,bad)
        bad=self.stopped(plan);bad['details']['reason']='please replay this'
        with self.assertRaises(ValueError):self.evaluate(plan,bad,owned_process=None)
        bad=deepcopy(proof);bad['kind']='file_written'
        with self.assertRaises(ValueError):self.evaluate(plan,bad)

    def test_evaluation_is_inert_and_detached(self):
        plan=self.plan();proof=self.adapter.run(plan);raw=wire(proof);policy=wire(self.policy)
        with (patch('builtins.open',side_effect=AssertionError('File I/O')),
              patch('pathlib.Path.open',side_effect=AssertionError('Path I/O')),
              patch('subprocess.Popen',side_effect=AssertionError('Process launch'))):
            result=evaluate_direct_evidence(plan,raw,current_binding_raw=policy,dispatch_state='sent')
        result['observed_details']['target']='mutated'
        self.assertNotEqual(self.evaluate(plan,proof)['observed_details']['target'],'mutated')

    def test_eligibility_requires_owner_recheck_at_publication(self):
        plan=self.plan();proof=self.adapter.run(plan);review=self.evaluate(plan,proof)
        self.assertTrue(review['terminal_eligible']);self.assertTrue(review['publication_recheck_required'])
        changed=wire(dict(self.policy,epoch='next-epoch'))
        fresh=self.evaluate(plan,proof,current_binding_raw=changed)
        self.assertFalse(fresh['terminal_eligible']);self.assertFalse(fresh['durable_completion'])


class JournalBoundaryTests(EvidenceFixture,unittest.TestCase):
    """Exercise existing admission durability around synthetic effects and receipts."""
    def test_synthetic_effect_ack_loss_late_owner_and_publication_failure(self):
        for fault in ('lost_ack','cancelled','late_owner','malformed','record_failure','recorded_then_lost_ack','none'):
            with self.subTest(fault=fault),tempfile.TemporaryDirectory(prefix='aurora-direct-evidence-265-') as directory:
                root=Path(directory);self.adapter=SyntheticAdapter();plan=self.plan();proof=None
                journal=MutationAdmissionJournal(root,session_id='fixture265');client='aurora-direct-contract-fixture-v1'
                def reserve():return journal.reserve(plan.admission_text(),client_id=client,request_id='request-a',message_id='job-a',command_name='DIRECT_EVIDENCE_FIXTURE')
                admission=reserve();self.assertEqual(admission['decision'],'admitted')
                proof=self.adapter.run(plan);review=None
                if fault!='lost_ack':
                    options={}
                    if fault=='cancelled':options['cancellation']='cancelled'
                    if fault=='late_owner':options['current_binding_raw']=wire(dict(self.policy,epoch='new'))
                    if fault=='malformed':proof['intent_sha256']='f'*64
                    try:review=self.evaluate(plan,proof,**options)
                    except ValueError:pass  # Caller must leave reservation unresolved.
                if review and review['terminal_eligible']:
                    receipt=dict(client_id=client,request_id='request-a',mutation_admission_id=admission['admission_id'],
                        command_digest=admission['command_digest'],terminal=True,status=review['status'],direct_evidence=review)
                    try:
                        if fault=='record_failure':
                            with patch.object(journal,'record_terminal',side_effect=OSError('synthetic disk fault')):journal.record_terminal(receipt)
                        else:
                            self.assertTrue(journal.record_terminal(receipt))
                            if fault=='recorded_then_lost_ack':raise OSError('synthetic ack lost after durable write')
                    except OSError:pass  # No retry or new success claim.
                journal=MutationAdmissionJournal(root,session_id='restart265')
                expected='duplicate_terminal' if fault in ('none','recorded_then_lost_ack') else 'duplicate_uncertain'
                duplicate=reserve();self.assertEqual(duplicate['decision'],expected)
                self.assertEqual(self.adapter.effects,[('write','notes/output.txt')])
                if expected=='duplicate_terminal':self.assertEqual(duplicate['terminal_receipt']['direct_evidence']['effects'],'write_observed')
                changed=self.plan(text='different')
                conflict=journal.reserve(changed.admission_text(),client_id=client,request_id='request-a')
                self.assertEqual(conflict['decision'],'request_conflict')
            self.assertFalse(root.exists())


if __name__=='__main__':unittest.main()
