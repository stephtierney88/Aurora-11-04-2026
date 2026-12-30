"""DE1a writes only inside exact owned NTFS fixtures; no runtime activation."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aurora_control_plane import MutationAdmissionJournal
from aurora_direct_contract import parse_direct_binding, prepare_direct_request
from aurora_direct_evidence import evaluate_direct_evidence
from aurora_direct_write import DirectWriteError, _WindowsWriter, write_direct_file
from aurora_runtime_work import CancellationDomain
from tests.test_direct_contract import binding, request, wire

OWNED = []


@unittest.skipUnless(os.name == 'nt', 'Windows NTFS write adapter qualification')
class DirectWriteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='aurora-direct-write-267-')
        self.root = Path(self.temp.name)
        OWNED.append(str(self.root))
        self.addCleanup(self.cleanup)
        self.b = binding()
        self.b['workspace_root'] = str(self.root)
        self.b['limits']['timeout_seconds'] = 30
        self.target = self.root/'notes'/'output.txt'
        self.target.parent.mkdir()
        self.original = b'original\x00\xff\r\n' * 6000
        self.domain = CancellationDomain()
        self.token = self.domain.token()
        self.artifacts = []
        self.editor = 'clean'

    def cleanup(self):
        self.temp.cleanup()
        self.assertFalse(self.root.exists())

    def plan(self, *, replace=False, text='new text\x00\n', **payload):
        r = request('write_file')
        r['payload'].update(text=text, expected_sha256=hashlib.sha256(self.original).hexdigest() if replace else 'absent')
        r['payload'].update(payload)
        return prepare_direct_request(wire(r), binding_raw=wire(self.b))

    def replacement(self, **kwargs):
        self.target.write_bytes(self.original)
        self.b['file_write_mode'] = 'in_place_with_backup'
        return self.plan(replace=True, **kwargs)

    def write(self, plan=None, **kwargs):
        return write_direct_file(plan or self.plan(), current_binding=lambda: wire(self.b), check=self.token.check,
                                 editor_state=kwargs.pop('editor_state',lambda _: self.editor),
                                 retain_artifact=kwargs.pop('retain_artifact',self.artifacts.append), **kwargs)

    def observation(self, error):
        return json.loads(error.exception.observation)

    def test_create_exact_utf8_and_evidence(self):
        text = 'Hello 🌌\n\x00end'
        plan = self.plan(text=text)
        result = self.write(plan)
        self.assertEqual(self.target.read_bytes(), text.encode())
        self.assertEqual(self.artifacts, [])
        observed = json.loads(result.observation)
        self.assertTrue(observed['mutation_verified'])
        self.assertTrue(observed['cleanup_complete'])
        self.assertIsNone(observed['backup'])
        review = evaluate_direct_evidence(plan,result.evidence,current_binding_raw=wire(self.b),dispatch_state='sent')
        self.assertTrue(review['terminal_eligible'])
        self.assertFalse(review['durable_completion'])

    def test_create_never_overwrites_existing_name(self):
        self.target.write_bytes(self.original)
        with self.assertRaises(DirectWriteError): self.write()
        self.assertEqual(self.target.read_bytes(), self.original)
        self.assertFalse(self.artifacts)

    def test_default_refuses_replacement_without_changing_legacy_wire(self):
        self.target.write_bytes(self.original)
        raw=wire(self.b)
        self.assertNotIn('file_write_mode', parse_direct_binding(raw))
        plan=self.plan(replace=True)
        self.assertNotIn(b'file_write_mode', plan.wire)
        with self.assertRaisesRegex(ValueError, 'explicit in_place_with_backup'): self.write(plan)
        self.assertEqual(self.target.read_bytes(), self.original)
        for invalid in (None, True, 7, 'atomic', [], {}):
            b=dict(self.b,file_write_mode=invalid)
            with self.assertRaises(ValueError): parse_direct_binding(wire(b))

    def test_exact_replacement_preserves_original_and_file_identity(self):
        plan=self.replacement(text='short')
        old_id=self.target.stat().st_ino
        result=self.write(plan)
        self.assertEqual(self.target.read_bytes(), b'short')
        self.assertEqual(self.target.stat().st_ino, old_id)
        observed=json.loads(result.observation)
        self.assertTrue(observed['original_preserved'])
        self.assertTrue(observed['backup']['verified'])
        self.assertEqual(Path(observed['backup']['path']).read_bytes(),self.original)
        self.assertEqual(self.artifacts[0]['verified'],False)  # registration is a candidate
        self.assertEqual(self.artifacts[0]['source_target'],str(self.target).lower())
        self.assertFalse(observed['atomic_replace'])

    def test_empty_and_growing_replacements(self):
        for original,text in ((b'long original',''),(b'', 'much longer content')):
            with self.subTest(text=text):
                self.original=original
                result=self.write(self.replacement(text=text))
                self.assertEqual(self.target.read_bytes(),text.encode())
                self.assertEqual(Path(json.loads(result.observation)['backup']['path']).read_bytes(),original)

    def test_stale_hash_and_missing_replace_reject_without_backup(self):
        plan=self.replacement()
        self.target.write_bytes(b'new user work')
        with self.assertRaisesRegex(DirectWriteError,'source_revision_mismatch'):self.write(plan)
        self.assertEqual(self.target.read_bytes(),b'new user work')
        self.target.unlink()
        with self.assertRaises(DirectWriteError):self.write(plan)
        self.assertFalse(self.artifacts)

    def test_dirty_or_unknown_editor_rejects_and_explicit_disk_mode_is_recorded(self):
        for state in ('dirty','unknown',None,False):
            self.editor=state
            with self.assertRaisesRegex(DirectWriteError,'editor_conflict_or_unknown'):self.write()
            self.assertFalse(self.target.exists())
        self.editor='disk_only_authorized'
        result=self.write()
        self.assertEqual(json.loads(result.observation)['editor_state'],self.editor)

    def test_cancel_before_effect_preserves_existing_file(self):
        plan=self.replacement()
        self.domain.cancel('stop')
        with self.assertRaises(DirectWriteError) as error:self.write(plan)
        self.assertEqual(error.exception.reason,'cancelled')
        self.assertFalse(self.observation(error)['mutation_entered'])
        self.assertEqual(self.target.read_bytes(),self.original)
        self.assertFalse(self.artifacts)

    def test_artifact_registration_failure_and_collision_preserve_target(self):
        plan=self.replacement()
        with self.assertRaises(DirectWriteError):self.write(plan,retain_artifact=lambda _: True)
        self.assertEqual(self.target.read_bytes(),self.original)
        self.assertEqual(len(list(self.target.parent.iterdir())),1)
        def colliding(artifact):
            self.artifacts.append(artifact)
            Path(artifact['path']).write_bytes(b'preexisting collision')
        with self.assertRaises(DirectWriteError):self.write(plan,retain_artifact=colliding)
        self.assertEqual(Path(self.artifacts[0]['path']).read_bytes(),b'preexisting collision')
        self.assertEqual(self.target.read_bytes(),self.original)

    def test_backup_failure_and_failed_verification_do_not_touch_target(self):
        plan=self.replacement()
        original_write=_WindowsWriter.write
        def partial(api,handle,data):
            original_write(api,handle,data[:4])
            raise OSError('injected backup failure')
        with patch.object(_WindowsWriter,'write',partial):
            with self.assertRaises(DirectWriteError) as error:self.write(plan)
        observed=self.observation(error)
        self.assertFalse(observed['mutation_entered'])
        self.assertFalse(observed['backup']['verified'])
        self.assertEqual(self.target.read_bytes(),self.original)
        self.assertEqual(Path(observed['backup']['path']).read_bytes(),self.original[:4])
        original_read=_WindowsWriter.read
        first=None
        def corrupt_backup(api,handle,count):
            nonlocal first
            if first is None:first=handle
            chunk=original_read(api,handle,count)
            if handle!=first and chunk:return b'X'+chunk[1:]
            return chunk
        with patch.object(_WindowsWriter,'read',corrupt_backup):
            with self.assertRaisesRegex(DirectWriteError,'backup_verification_failed'):self.write(plan)
        self.assertEqual(self.target.read_bytes(),self.original)

    def test_partial_target_write_is_uncertain_with_verified_original(self):
        plan=self.replacement(text='new replacement')
        original_write=_WindowsWriter.write
        def partial(api,handle,data):
            if data==b'new replacement':
                original_write(api,handle,data[:3])
                raise OSError('injected target failure')
            return original_write(api,handle,data)
        with patch.object(_WindowsWriter,'write',partial):
            with self.assertRaises(DirectWriteError) as error:self.write(plan)
        observed=self.observation(error)
        self.assertTrue(observed['mutation_entered'])
        self.assertFalse(observed['mutation_verified'])
        self.assertTrue(observed['original_preserved'])
        self.assertEqual(Path(observed['backup']['path']).read_bytes(),self.original)
        self.assertEqual(self.target.read_bytes()[:3],b'new')
        self.assertFalse(evaluate_direct_evidence(plan,error.exception.evidence,current_binding_raw=wire(self.b),dispatch_state='sent')['terminal_eligible'])

    def test_cancellation_after_target_write_retains_observation_and_original(self):
        plan=self.replacement(text='stop here')
        original_write=_WindowsWriter.write
        def cancel(api,handle,data):
            count=original_write(api,handle,data)
            if data==b'stop here':self.domain.cancel('after write')
            return count
        with patch.object(_WindowsWriter,'write',cancel):
            with self.assertRaises(DirectWriteError) as error:self.write(plan)
        self.assertEqual(error.exception.reason,'cancelled')
        self.assertTrue(self.observation(error)['original_preserved'])
        self.assertFalse(self.observation(error)['mutation_verified'])

    def test_flush_failure_after_target_write_is_uncertain(self):
        plan=self.replacement(text='flushed?')
        original=_WindowsWriter.flush
        calls=[]
        def flush(api,handle):
            calls.append(handle)
            if len(calls)==2:raise OSError('target flush fault')
            return original(api,handle)
        with patch.object(_WindowsWriter,'flush',flush):
            with self.assertRaises(DirectWriteError) as error:self.write(plan)
        self.assertEqual(self.target.read_bytes(),b'flushed?')
        self.assertTrue(self.observation(error)['original_preserved'])
        self.assertFalse(self.observation(error)['mutation_verified'])

    def test_owner_change_after_backup_stops_before_target_mutation(self):
        plan=self.replacement()
        original=_WindowsWriter.flush
        def flush(api,handle):
            original(api,handle)
            self.b['revision']=2
        with patch.object(_WindowsWriter,'flush',flush):
            with self.assertRaisesRegex(DirectWriteError,'owner_or_policy_changed') as error:self.write(plan)
        self.assertFalse(self.observation(error)['mutation_entered'])
        self.assertEqual(self.target.read_bytes(),self.original)

    def test_timeout_before_target_mutation_keeps_original(self):
        plan=self.replacement()
        clock=[0.0]
        original=_WindowsWriter.flush
        def flush(api,handle):
            original(api,handle);clock[0]=40.0
        with patch('aurora_direct_write.time.monotonic',side_effect=lambda:clock[0]),patch.object(_WindowsWriter,'flush',flush):
            with self.assertRaisesRegex(DirectWriteError,'timeout') as error:self.write(plan)
        self.assertFalse(self.observation(error)['mutation_entered'])
        self.assertEqual(self.target.read_bytes(),self.original)

    def test_source_limit_and_wrong_node_do_not_mutate(self):
        plan=self.replacement()
        with self.target.open('wb') as output:output.truncate(16*1024*1024+1)
        with patch.object(_WindowsWriter,'read',side_effect=AssertionError('over bound must not read')):
            with self.assertRaisesRegex(DirectWriteError,'source_exceeds_verification_bound'):self.write(plan)
        self.assertFalse(self.artifacts)
        self.target.unlink();self.target.mkdir()
        with self.assertRaises(DirectWriteError):self.write(plan)
        self.assertTrue(self.target.is_dir())

    def test_short_write_progress_is_completed_without_replaying_prefix(self):
        original=_WindowsWriter.write
        def short(api,handle,data):return original(api,handle,data[:3])
        with patch.object(_WindowsWriter,'write',short):self.write(self.plan(text='ninebytes'))
        self.assertEqual(self.target.read_bytes(),b'ninebytes')

    def test_create_name_race_never_overwrites_other_writer(self):
        original=_WindowsWriter.open_target
        def race(api,path,*,create):
            if path==self.target:self.target.write_bytes(b'other writer won')
            return original(api,path,create=create)
        with patch.object(_WindowsWriter,'open_target',race):
            with self.assertRaises(DirectWriteError):self.write()
        self.assertEqual(self.target.read_bytes(),b'other writer won')

    def test_owner_change_after_successful_write_withholds_completion(self):
        plan=self.replacement(text='written')
        original=_WindowsWriter.close
        def close(api,handle):
            original(api,handle);self.b['epoch']='other-owner'
        with patch.object(_WindowsWriter,'close',close):
            with self.assertRaisesRegex(DirectWriteError,'owner_or_policy_changed') as error:self.write(plan)
        self.assertTrue(self.observation(error)['mutation_verified'])
        self.assertTrue(self.observation(error)['cleanup_complete'])
        self.assertEqual(self.target.read_bytes(),b'written')

    def test_mode_change_conflicts_with_same_admission_id(self):
        plan=self.plan()
        journal=MutationAdmissionJournal(self.root/'mode-journal')
        def reserve(p):return journal.reserve(p.admission_text(),client_id='write-mode-fixture',request_id='request-a')
        self.assertEqual(reserve(plan)['decision'],'admitted')
        self.b['file_write_mode']='in_place_with_backup'
        self.assertEqual(reserve(self.plan())['decision'],'request_conflict')

    def test_no_runtime_write_route_and_result_does_not_include_content(self):
        root=Path(__file__).resolve().parents[1]
        self.assertNotIn('import aurora_direct_write',(root/'aurora2.py').read_text(encoding='utf-8'))
        result=self.write(self.plan(text='private fixture contents'))
        self.assertNotIn('private fixture contents',repr(result))
        self.assertFalse(json.loads(result.observation)['durable_completion'])

    def test_editor_changes_during_preparation_stop_replacement(self):
        plan=self.replacement()
        calls=[]
        def editor(target):
            calls.append(target)
            return 'dirty' if len(calls)==3 else 'clean'
        with self.assertRaisesRegex(DirectWriteError,'editor_conflict_or_unknown') as error:self.write(plan,editor_state=editor)
        self.assertFalse(self.observation(error)['mutation_entered'])
        self.assertTrue(self.observation(error)['original_preserved'])
        self.assertEqual(self.target.read_bytes(),self.original)

    def test_hard_link_and_existing_writer_reject(self):
        plan=self.replacement()
        alias=self.root/'alias.txt';os.link(self.target,alias)
        with self.assertRaisesRegex(DirectWriteError,'hard_link_rejected'):self.write(plan)
        alias.unlink()
        with self.target.open('rb'):
            with self.assertRaises(DirectWriteError):self.write(plan)
        self.assertEqual(self.target.read_bytes(),self.original)

    def test_live_target_lock_blocks_writer_reader_delete_and_rename(self):
        plan=self.replacement()
        attempts=[]
        def retain(artifact):
            self.artifacts.append(artifact)
            for action in (lambda:self.target.open('wb'),lambda:self.target.open('rb'),
                           lambda:self.target.unlink(),lambda:self.target.rename(self.root/'renamed.txt')):
                with self.assertRaises(OSError):action()
                attempts.append('blocked')
        self.write(plan,retain_artifact=retain)
        self.assertEqual(len(attempts),4)

    def test_create_cancel_after_name_creation_preserves_partial_evidence(self):
        original=_WindowsWriter.open_target
        def opening(api,path,*,create):
            handle=original(api,path,create=create)
            self.domain.cancel('after create')
            return handle
        with patch.object(_WindowsWriter,'open_target',opening):
            with self.assertRaises(DirectWriteError) as error:self.write()
        self.assertTrue(self.observation(error)['mutation_entered'])
        self.assertTrue(self.target.exists())
        self.assertEqual(self.target.read_bytes(),b'')

    def test_close_ack_loss_does_not_report_success_and_closes_all_handles(self):
        plan=self.replacement()
        original_close=_WindowsWriter.close
        calls=[]
        def close(api,handle):
            original_close(api,handle);calls.append(handle)
            if len(calls)==1:raise OSError('close acknowledgement loss')
        with patch.object(_WindowsWriter,'close',close):
            with self.assertRaises(DirectWriteError) as error:self.write(plan)
        self.assertTrue(self.observation(error)['mutation_verified'])
        self.assertFalse(self.observation(error)['cleanup_complete'])
        self.assertGreater(len(calls),2)
        self.target.rename(self.root/'after-close.txt')

    def test_duplicate_after_write_or_receipt_loss_does_not_reexecute(self):
        for terminal in (False,True):
            with self.subTest(terminal=terminal):
                plan=self.replacement()
                root=self.root/f'journal-{terminal}'
                journal=MutationAdmissionJournal(root)
                def reserve(plan=plan):
                    return journal.reserve(plan.admission_text(),client_id='direct-write-fixture',request_id='request-a')
                admission=reserve();self.assertEqual(admission['decision'],'admitted')
                result=self.write(plan)
                if terminal:
                    receipt=dict(client_id='direct-write-fixture',request_id='request-a',
                                 mutation_admission_id=admission['admission_id'],command_digest=admission['command_digest'],
                                 terminal=True,status='file_written')
                    self.assertTrue(journal.record_terminal(receipt))
                journal=MutationAdmissionJournal(root)
                before=len(self.artifacts)
                with patch.object(_WindowsWriter,'open_target',side_effect=AssertionError('no retry')):
                    self.assertEqual(reserve()['decision'],'duplicate_terminal' if terminal else 'duplicate_uncertain')
                    changed=self.plan(replace=True,text='different')
                    self.assertEqual(reserve(changed)['decision'],'request_conflict')
                self.assertEqual(len(self.artifacts),before)


if __name__=='__main__':unittest.main()
