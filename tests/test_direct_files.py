"""DE1a actual disk reads in owned local fixtures; no provider/input/process use."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aurora_control_plane import MutationAdmissionJournal
from aurora_direct_contract import prepare_direct_request
from aurora_direct_evidence import evaluate_direct_evidence
from aurora_direct_files import (DirectReadError, MAX_SOURCE_BYTES, READ_BLOCK_BYTES,
                                 _WindowsFiles, read_direct_file)
from aurora_runtime_work import CancellationDomain, WorkCancelled
from tests.test_direct_contract import binding, request, wire

OWNED = []


@unittest.skipUnless(os.name == 'nt', 'Windows NTFS adapter qualification')
class DirectFilesTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='aurora-direct-files-266-')
        self.root = Path(self.temporary.name)
        OWNED.append(str(self.root))
        self.addCleanup(self.cleanup)
        self.b = binding()
        self.b['workspace_root'] = str(self.root)
        self.b['limits']['timeout_seconds'] = 30
        self.target = self.root / 'notes' / 'input.txt'
        self.target.parent.mkdir()
        self.content = b'alpha\x00\xff\r\n' + bytes(range(256)) * 600
        self.target.write_bytes(self.content)
        self.domain = CancellationDomain()
        self.token = self.domain.token()

    def cleanup(self):
        self.temporary.cleanup()
        self.assertFalse(self.root.exists())

    def plan(self, *, content=None, **payload):
        r = request()
        r['payload'].update(expected_sha256=hashlib.sha256(self.content if content is None else content).hexdigest())
        r['payload'].update(payload)
        return prepare_direct_request(wire(r), binding_raw=wire(self.b))

    def read(self, plan=None, **kwargs):
        return read_direct_file(plan or self.plan(), current_binding=lambda: wire(self.b),
                                check=kwargs.pop('check', self.token.check), **kwargs)

    def test_exact_binary_range_and_evidence(self):
        plan = self.plan(offset=READ_BLOCK_BYTES-4, limit=25)
        result = self.read(plan)
        self.assertEqual(result.content, self.content[READ_BLOCK_BYTES-4:READ_BLOCK_BYTES+21])
        evidence = json.loads(result.evidence)
        self.assertEqual(evidence['details']['source_bytes'], len(self.content))
        self.assertEqual(evidence['details']['content_sha256'], hashlib.sha256(result.content).hexdigest())
        observation = json.loads(result.observation)
        self.assertEqual(observation['verified_bytes'], len(self.content))
        self.assertEqual(observation['source_bytes_omitted'], len(self.content)-25)
        self.assertEqual(observation['unsaved_editor_state'], 'unknown')
        self.assertNotIn(repr(result.content), repr(result))
        review = evaluate_direct_evidence(plan, result.evidence, current_binding_raw=wire(self.b), dispatch_state='sent')
        self.assertTrue(review['terminal_eligible'])
        self.assertFalse(review['durable_completion'])
        self.assertIsNone(review['task_success'])

    def test_empty_eof_and_beyond_eof(self):
        for offset in (len(self.content)-3, len(self.content), len(self.content)+100):
            with self.subTest(offset=offset):
                self.assertEqual(self.read(self.plan(offset=offset, limit=8)).content, self.content[offset:offset+8])
        self.target.write_bytes(b'')
        self.assertEqual(self.read(self.plan(content=b'')).content, b'')

    def test_stale_source_has_no_result_and_preserves_file(self):
        plan = self.plan()
        self.target.write_bytes(b'changed')
        with self.assertRaisesRegex(DirectReadError, 'source_revision_mismatch'):
            self.read(plan)
        self.assertEqual(self.target.read_bytes(), b'changed')

    def test_missing_file_and_wrong_node_type(self):
        self.target.unlink()
        with self.assertRaises(OSError): self.read()
        self.target.mkdir()
        with self.assertRaisesRegex(DirectReadError, 'unexpected_node_type'): self.read()

    def test_hard_link_is_rejected_before_content_read(self):
        alias = self.root / 'alias.txt'
        os.link(self.target, alias)
        with patch.object(_WindowsFiles, 'read', side_effect=AssertionError('must not read')):
            with self.assertRaisesRegex(DirectReadError, 'hard_link_rejected'): self.read()
        self.assertEqual(alias.read_bytes(), self.content)

    def test_symlink_target_and_parent_are_rejected(self):
        # Developer mode/privilege is required by Windows to create these fixtures.
        target_link = self.root/'target-link.txt'
        try:
            os.symlink(self.target, target_link)
        except OSError as error:
            if getattr(error, 'winerror', None) == 1314:
                self.skipTest('Host cannot create symlink fixture; reparse flag rejection also has injected coverage')
            raise
        parent_link = self.root/'linked-notes'
        os.symlink(self.target.parent, parent_link, target_is_directory=True)
        for relative in ('target-link.txt', 'linked-notes/input.txt'):
            with self.subTest(relative=relative), patch.object(_WindowsFiles, 'read', side_effect=AssertionError('must not read')):
                with self.assertRaisesRegex(DirectReadError, 'ordinary_disk_node_required'):
                    self.read(self.plan(path=relative))

    def test_existing_writer_sharing_conflict(self):
        with self.target.open('r+b'):
            with self.assertRaises(OSError): self.read()
        self.assertEqual(self.read().content, self.content[:128])

    def test_open_read_prevents_normal_write_delete_and_parent_rename(self):
        original = _WindowsFiles.read
        attempts = []
        def during_read(api, handle, count):
            if not attempts:
                for action in (lambda: self.target.open('wb'), lambda: self.target.unlink(),
                               lambda: self.target.parent.rename(self.root/'renamed')):
                    with self.assertRaises(OSError): action()
                    attempts.append('blocked')
            return original(api, handle, count)
        with patch.object(_WindowsFiles, 'read', during_read): self.read()
        self.assertEqual(len(attempts), 3)
        self.assertEqual(self.target.read_bytes(), self.content)

    def test_cancel_before_open_and_after_first_block(self):
        self.domain.cancel('stop before open')
        with patch.object(_WindowsFiles, 'open', side_effect=AssertionError('must not open')):
            with self.assertRaises(WorkCancelled): self.read()
        self.token = self.domain.token()
        original = _WindowsFiles.read
        calls = []
        def cancel_read(api, handle, count):
            chunk = original(api, handle, count)
            calls.append(count)
            self.domain.cancel('stop after block')
            return chunk
        with patch.object(_WindowsFiles, 'read', cancel_read):
            with self.assertRaises(WorkCancelled): self.read()
        self.assertEqual(calls, [READ_BLOCK_BYTES])
        self.target.rename(self.root/'after-cancel.txt')  # all handles released

    def test_changed_owner_before_and_during_read(self):
        plan = self.plan()
        self.b['revision'] += 1
        with patch.object(_WindowsFiles, 'open', side_effect=AssertionError('must not open')):
            with self.assertRaisesRegex(DirectReadError, 'owner_or_policy_changed'): self.read(plan)
        self.b['revision'] -= 1
        original = _WindowsFiles.read
        def change_owner(api, handle, count):
            self.b['epoch'] = 'changed-epoch'
            return original(api, handle, count)
        with patch.object(_WindowsFiles, 'read', change_owner):
            with self.assertRaisesRegex(DirectReadError, 'owner_or_policy_changed'): self.read(plan)

    def test_timeout_during_read(self):
        clock = [10.0]
        original = _WindowsFiles.read
        def exceed(api, handle, count):
            chunk = original(api, handle, count)
            clock[0] += 31
            return chunk
        with patch('aurora_direct_files.time.monotonic', side_effect=lambda: clock[0]), patch.object(_WindowsFiles, 'read', exceed):
            with self.assertRaisesRegex(DirectReadError, 'timeout'): self.read()

    def test_source_cap_rejects_before_content_io(self):
        with self.target.open('wb') as output: output.truncate(MAX_SOURCE_BYTES + 1)
        with patch.object(_WindowsFiles, 'read', side_effect=AssertionError('must not read')):
            with self.assertRaisesRegex(DirectReadError, 'source_exceeds_verification_bound'): self.read()

    def test_exact_source_bound_retains_only_requested_bytes(self):
        content = b'x' * MAX_SOURCE_BYTES
        self.target.write_bytes(content)
        result = self.read(self.plan(content=content, offset=MAX_SOURCE_BYTES-5, limit=9))
        self.assertEqual(result.content, b'x'*5)
        self.assertEqual(json.loads(result.observation)['verified_bytes'], MAX_SOURCE_BYTES)

    def test_reparse_flag_and_handle_alias_reject_before_bytes(self):
        # Inject Win32 reports to cover validation even without symlink privilege.
        original = _WindowsFiles.__init__
        for fault in ('reparse', 'alias', 'unknown_path', 'remote', 'filesystem'):
            def initialize(api):
                original(api)
                if fault == 'reparse':
                    info = api.api.GetFileInformationByHandle
                    def report(handle, target):
                        success = info(handle, target)
                        target._obj.attributes |= 0x400
                        return success
                    api.api.GetFileInformationByHandle = report
                elif fault in ('alias', 'unknown_path'):
                    def report(handle, target, size, flags):
                        if fault == 'unknown_path': return 0
                        target.value = 'different-handle-path'
                        return len(target.value)
                    api.api.GetFinalPathNameByHandleW = report
                elif fault == 'remote':
                    api.api.GetDriveTypeW = lambda anchor: 4
                else:
                    def report(anchor, name, size, serial, maxlen, flags, fs, capacity):
                        fs.value = 'ReFS'
                        return 1
                    api.api.GetVolumeInformationW = report
            with self.subTest(fault=fault), patch.object(_WindowsFiles, '__init__', initialize), patch.object(_WindowsFiles, 'read', side_effect=AssertionError('must not read')):
                with self.assertRaises(DirectReadError): self.read()

    def test_unsupported_operation_off_policy_and_invalid_owner_check(self):
        for op in ('write_file', 'run_process'):
            plan = prepare_direct_request(wire(request(op)), binding_raw=wire(self.b))
            with patch.object(_WindowsFiles, 'open', side_effect=AssertionError('must not open')):
                with self.assertRaisesRegex(DirectReadError, 'read_only_adapter'): self.read(plan)
        with self.assertRaisesRegex(DirectReadError, 'invalid_owner_check'): self.read(check=lambda: False)
        plan = self.plan()
        self.b['mode'] = 'off'
        with self.assertRaisesRegex(DirectReadError, 'owner_or_policy_changed'): self.read(plan)

    def test_partial_os_failure_closes_all_handles(self):
        original_open, original_close = _WindowsFiles.open, _WindowsFiles.close
        opened, closed = [], []
        def opening(api, path, directory):
            handle = original_open(api, path, directory); opened.append(handle); return handle
        def closing(api, handle):
            original_close(api, handle); closed.append(handle)
        with patch.object(_WindowsFiles, 'open', opening), patch.object(_WindowsFiles, 'close', closing), patch.object(_WindowsFiles, 'read', side_effect=OSError('injected read failure')):
            with self.assertRaisesRegex(OSError, 'injected read'): self.read()
        self.assertEqual(closed, list(reversed(opened)))
        self.target.rename(self.root/'after-failure.txt')

    def test_metadata_or_path_changed_after_open_rejects(self):
        original = _WindowsFiles.inspect
        for mutation in ('file_id', 'size', 'attributes', 'links'):
            calls = []
            def inspect(api, handle, path, directory):
                observed = original(api, handle, path, directory)
                if not directory:
                    calls.append(1)
                    if len(calls) > 1: observed[mutation] += 1
                return observed
            with self.subTest(mutation=mutation), patch.object(_WindowsFiles, 'inspect', inspect):
                with self.assertRaisesRegex(DirectReadError, 'source_changed'): self.read()

    def test_shortened_or_growing_read_rejects(self):
        original = _WindowsFiles.read
        for fault in ('short', 'extra'):
            def read(api, handle, count):
                if fault == 'short': return b''
                return b'x' if count == 1 else original(api, handle, count)
            with self.subTest(fault=fault), patch.object(_WindowsFiles, 'read', read):
                with self.assertRaisesRegex(DirectReadError, 'source_changed'): self.read()

    def test_current_binding_rechecked_after_handles_closed(self):
        original = _WindowsFiles.close
        def close(api, handle):
            original(api, handle)
            self.b['revision'] = 2
        with patch.object(_WindowsFiles, 'close', close):
            with self.assertRaisesRegex(DirectReadError, 'owner_or_policy_changed'): self.read()

    def test_close_failure_prevents_result_and_attempts_remaining_cleanup(self):
        original_open, original_close = _WindowsFiles.open, _WindowsFiles.close
        opened, closed = [], []
        def opening(api, path, directory):
            handle = original_open(api, path, directory); opened.append(handle); return handle
        def closing(api, handle):
            original_close(api, handle); closed.append(handle)
            if len(closed) == 1: raise OSError('injected close acknowledgement loss')
        with patch.object(_WindowsFiles, 'open', opening), patch.object(_WindowsFiles, 'close', closing):
            with self.assertRaisesRegex(OSError, 'close acknowledgement'): self.read()
        self.assertEqual(closed, list(reversed(opened)))

    def test_raw_handle_final_path_is_checked_again_after_stream(self):
        original = _WindowsFiles.__init__
        streamed = []
        original_read = _WindowsFiles.read
        def reading(api, handle, count):
            chunk = original_read(api, handle, count)
            if count == 1: streamed.append(True)
            return chunk
        def initialize(api):
            original(api)
            final = api.api.GetFinalPathNameByHandleW
            def report(handle, buffer, capacity, flags):
                count = final(handle, buffer, capacity, flags)
                if streamed:
                    buffer.value = 'changed-path'
                    count = len(buffer.value)
                return count
            api.api.GetFinalPathNameByHandleW = report
        with patch.object(_WindowsFiles, '__init__', initialize), patch.object(_WindowsFiles, 'read', reading):
            with self.assertRaisesRegex(DirectReadError, 'handle_path_changed'): self.read()

    def test_no_runtime_route_or_private_receipt_store(self):
        source = (Path(__file__).resolve().parents[1]/'aurora2.py').read_text(encoding='utf-8')
        self.assertNotIn('import aurora_direct_files', source)
        result = self.read()
        self.assertFalse(json.loads(result.observation)['durable_completion'])
        self.assertEqual(sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob('*')), ['notes','notes/input.txt'])

    def test_shared_journal_restart_never_reexecutes_read(self):
        for terminal in (False, True):
            with self.subTest(terminal=terminal):
                path = self.root/f'journal-{terminal}'
                plan = self.plan()
                journal = MutationAdmissionJournal(path)
                def reserve():
                    return journal.reserve(plan.admission_text(), client_id='direct-read-fixture', request_id='request-a',
                                           message_id='job-a', command_name='DIRECT_READ_FIXTURE')
                admission = reserve()
                self.assertEqual(admission['decision'], 'admitted')
                result = self.read(plan)
                review = evaluate_direct_evidence(plan, result.evidence, current_binding_raw=wire(self.b), dispatch_state='sent')
                if terminal:
                    receipt = dict(client_id='direct-read-fixture', request_id='request-a',
                                   mutation_admission_id=admission['admission_id'],
                                   command_digest=admission['command_digest'], terminal=True,
                                   status=review['status'], direct_evidence=review)
                    self.assertTrue(journal.record_terminal(receipt))
                journal = MutationAdmissionJournal(path)
                with patch.object(_WindowsFiles, 'open', side_effect=AssertionError('duplicate must not reopen')):
                    self.assertEqual(reserve()['decision'], 'duplicate_terminal' if terminal else 'duplicate_uncertain')
                changed = self.plan(limit=13)
                self.assertEqual(journal.reserve(changed.admission_text(), client_id='direct-read-fixture', request_id='request-a')['decision'], 'request_conflict')


if __name__ == '__main__':
    unittest.main()
