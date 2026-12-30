"""Exact export encoding and publication failures without importing live runtime."""
import copy
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / 'aurora2.py').read_text(encoding='utf-8-sig')
START = SOURCE.index('def _write_control_panel_json(')
END = SOURCE.index('\ndef write_command_execution_log(', START)
EXPORT_SOURCE = SOURCE[START:END]


class ControlPanelExportTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix='aurora-export344-')
        self.addCleanup(self.scratch.cleanup)
        self.path = Path(self.scratch.name) / 'state.json'
        self.path.write_bytes(b'previous complete snapshot')
        self.snapshot = {'messages': [{'text': 'line\n猫🌙', 'tags': ['a', 'b']}]}
        self.values = {}
        self.feedback = []
        self.ns = dict(json=json, os=os, time=time,
            control_panel_state_path=str(self.path),
            _last_control_panel_snapshot_write=0.0,
            CONTROL_PANEL_EXPORT_INTERVAL_SECONDS=2.0,
            build_control_panel_state_snapshot=Mock(side_effect=lambda: self.snapshot),
            set_runtime_value=self.values.__setitem__,
            summarize_runtime_text=lambda s, max_chars: s[:max_chars],
            append_runtime_feedback=self.feedback.append)
        exec(compile(EXPORT_SOURCE, str(ROOT / 'aurora2.py'), 'exec'), self.ns)

    def write(self, force=False):
        return self.ns['write_control_panel_state_snapshot'](force=force)

    def assert_failed_publication(self):
        self.assertEqual(self.path.read_bytes(), b'previous complete snapshot')
        self.assertFalse(Path(str(self.path) + '.tmp').exists())
        self.assertEqual(self.ns['_last_control_panel_snapshot_write'], 0.0)
        self.assertNotIn('control_panel_state_export_last_success_at_epoch', self.values)
        self.assertTrue(self.values['control_panel_state_export_last_error'])
        self.assertEqual(len(self.feedback), 1)

    def test_exact_pretty_bytes_for_supported_json_shapes(self):
        shapes = [None, True, False, 0, -2, 2**100, .25, float('inf'), float('nan'),
            '', 'line\r\n猫🌙\x00', [], {}, (1, 'two'),
            {None: 'null', 7: 'int', .25: 'float'}, self.snapshot,
            [{'text': 'x' * 200000}] * 2]
        for value in shapes:
            with self.subTest(value_type=type(value).__name__):
                before = io.StringIO(newline='\r\n')
                after = io.StringIO(newline='\r\n')
                json.dump(value, before, indent=2)
                self.ns['_write_control_panel_json'](after, value)
                self.assertEqual(after.getvalue().encode('utf-8'), before.getvalue().encode('utf-8'))

    def test_batches_keep_order_and_bound_fragment_count(self):
        value = [{'k': i, 'nested': [i, 'x']} for i in range(100)]
        chunks = list(json.JSONEncoder(indent=2).iterencode(value))
        stream = Mock()
        self.ns['_write_control_panel_json'](stream, value)
        expected = [''.join(chunks[i:i + 64]) for i in range(0, len(chunks), 64)]
        self.assertEqual([call.args[0] for call in stream.write.call_args_list], expected)
        self.assertLess(stream.write.call_count, len(chunks))

    def test_success_is_exact_and_does_not_mutate_snapshot(self):
        original = copy.deepcopy(self.snapshot)
        expected = Path(self.scratch.name) / 'expected.json'
        with expected.open('w', encoding='utf-8') as stream:
            json.dump(self.snapshot, stream, indent=2)
        self.assertTrue(self.write())
        self.assertEqual(self.path.read_bytes(), expected.read_bytes())
        self.assertEqual(self.snapshot, original)
        self.assertFalse(Path(str(self.path) + '.tmp').exists())
        self.assertEqual(self.values['control_panel_state_export_last_size_bytes'], self.path.stat().st_size)
        self.assertEqual(self.values['control_panel_state_export_last_error'], '')
        self.assertGreater(self.ns['_last_control_panel_snapshot_write'], 0)
        self.assertFalse(self.feedback)

    def test_throttle_force_and_retry_behavior_is_unchanged(self):
        self.assertTrue(self.write())
        self.ns['build_control_panel_state_snapshot'].reset_mock()
        self.assertFalse(self.write())
        self.ns['build_control_panel_state_snapshot'].assert_not_called()
        self.assertTrue(self.write(force=True))
        self.ns['build_control_panel_state_snapshot'].assert_called_once()

    def test_serialization_failures_preserve_previous_complete_file(self):
        cycle = []; cycle.append(cycle)
        for bad in ({'bad': object()}, {'cycle': cycle}, {(1, 2): 'bad key'}):
            with self.subTest(kind=next(iter(bad))):
                self.values.clear(); self.feedback.clear(); self.snapshot = bad
                self.assertFalse(self.write(force=True))
                self.assert_failed_publication()

    def test_build_failure_preserves_previous_complete_file(self):
        self.ns['build_control_panel_state_snapshot'].side_effect = OSError('build failed')
        self.assertFalse(self.write())
        self.assert_failed_publication()

    def test_mid_stream_write_failure_cleans_temp_and_can_retry(self):
        self.snapshot = {'items': list(range(300))}
        real_open = open
        class FailingStream:
            def __enter__(inner):
                inner.file = real_open(str(self.path) + '.tmp', 'w', encoding='utf-8')
                inner.calls = 0
                return inner
            def write(inner, block):
                inner.calls += 1
                if inner.calls == 2: raise OSError('disk write failed')
                return inner.file.write(block)
            def __exit__(inner, *args): inner.file.close()
        self.ns['open'] = lambda *a, **kw: FailingStream()
        self.assertFalse(self.write())
        self.assert_failed_publication()
        del self.ns['open']
        self.assertTrue(self.write())
        self.assertEqual(json.loads(self.path.read_text()), self.snapshot)

    def test_replace_failure_has_no_success_or_throttle_advancement(self):
        with patch.object(os, 'replace', side_effect=OSError('replace denied')):
            self.assertFalse(self.write())
        self.assert_failed_publication()
        self.assertTrue(self.write())

    def test_success_is_recorded_only_after_replace(self):
        replace = os.replace
        def observed(src, dst):
            self.assertNotIn('control_panel_state_export_last_success_at_epoch', self.values)
            self.assertEqual(self.ns['_last_control_panel_snapshot_write'], 0.0)
            self.assertEqual(self.path.read_bytes(), b'previous complete snapshot')
            replace(src, dst)
        with patch.object(os, 'replace', side_effect=observed):
            self.assertTrue(self.write())


if __name__ == '__main__':
    unittest.main()
