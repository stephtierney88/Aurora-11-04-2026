"""Exact diagnostic identities, bounded text and immutable evidence compatibility."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from aurora_execution_projection import inspection_snapshot, inspection_detail, inspection_limits, normalize_inspection
from aurora_execution_history import ExecutionHistory, SCHEMA as HISTORY_SCHEMA
from aurora_recording_store import RecordingStore, normalize_record
from aurora_task_continuation import TaskContinuation
from test_aurora_execution_inspector import fixture_state


class ProjectionLimitTests(unittest.TestCase):
    def state(self):
        state = fixture_state()
        return state, state['continuation']['active_task'], state['continuation']['active_task']['progress']

    def long_display(self):
        state, task, progress = self.state()
        task['stop_reason'] = 'synthetic reason ' * 20
        progress['requests'][0]['model'] = 'synthetic-model-' * 20
        progress['requests'][0]['prepared_settings']['reasoning_effort'] = 'synthetic effort ' * 20
        progress['commands'][0]['binding_names'] = ['synthetic-name-' * 20]
        return inspection_snapshot(state)

    def test_oversized_scalar_identities_are_rejected_without_source_mutation(self):
        for location, field in [('task', 'task_id'), ('events', 'identity'), ('commands', 'command_batch_id'),
                ('commands', 'origin_request_id'), ('commands', 'receipt_id'), ('commands', 'frame_request_id'),
                ('commands', 'readback_request_id'), ('requests', 'inference_request_id'),
                ('requests', 'recovery_from_request_id'), ('requests', 'recovery_ticket_id'), ('requests', 'frame_id')]:
            with self.subTest(location=location, field=field):
                state, task, progress = self.state()
                target = task if location == 'task' else progress[location][0]
                target[field] = 'x' * 161
                original = copy.deepcopy(state)
                snapshot = inspection_snapshot(state)
                self.assertFalse(snapshot['available'])
                self.assertIn('oversized', snapshot['unavailable_reason'])
                self.assertEqual(state, original)
                self.assertIn('unknown', inspection_detail(snapshot, 'commands', 'b1'))

    def test_nested_and_list_identities_cannot_be_shortened(self):
        for key, field in [('frame_provenance', 'session_id'), ('frame_provenance', 'frame_id'),
                           ('frame_artifact', 'artifact_name'), ('frame_artifact', 'sha256')]:
            state, _, progress = self.state()
            progress['requests'][0][key][field] = 'x' * 161
            self.assertFalse(inspection_snapshot(state)['available'])
        for key in ('readback_batch_ids', 'frame_batch_ids'):
            for value in ('x' * 161, 123, None):
                state, _, progress = self.state()
                progress['requests'][0][key] = [value]
                self.assertFalse(inspection_snapshot(state)['available'])

    def test_common_prefix_cannot_create_a_false_event_or_request_join(self):
        state, _, progress = self.state()
        prefix = 'x' * 160
        progress['commands'][0].update(command_batch_id=prefix + 'a', origin_request_id=prefix + 'b')
        progress['requests'][0]['inference_request_id'] = prefix + 'c'
        progress['events'] = [dict(sequence=1, kind='command_receipt', identity=prefix)]
        self.assertFalse(inspection_snapshot(state)['available'])

    def test_ids_below_boundary_are_preserved_and_join_exactly(self):
        state, _, progress = self.state()
        identity = 'r' * 159
        progress['requests'][0]['inference_request_id'] = identity
        progress['commands'][0]['origin_request_id'] = identity
        snapshot = inspection_snapshot(state)
        detail = inspection_detail(snapshot, 'commands', 'b1')
        self.assertEqual(detail['linked_records']['origin_request_id']['inference_request_id'], identity)
        self.assertNotIn('unknown', detail['linked_records']['origin_request_id'])

    def test_legacy_boundary_ids_remain_readable_but_cannot_join(self):
        state, _, progress = self.state()
        boundary = 'x' * 160
        progress['requests'][0].update(inference_request_id=boundary, recovery_from_request_id=boundary,
                                      readback_batch_ids=[boundary], frame_batch_ids=[boundary])
        progress['commands'][0].update(command_batch_id=boundary, origin_request_id=boundary,
                                      readback_request_id=boundary, frame_request_id=boundary)
        progress['events'] = [dict(sequence=1, kind='command_receipt', identity=boundary),
                              dict(sequence=2, kind='model_prepared', identity=boundary)]
        snapshot = inspection_snapshot(state)
        self.assertTrue(snapshot['available'])
        self.assertEqual(normalize_inspection(snapshot), snapshot)
        for sequence in (1, 2):
            detail = inspection_detail(snapshot, 'events', sequence)
            self.assertIsNone(detail['latest_command_in_snapshot'])
            self.assertIsNone(detail['latest_request_in_snapshot'])
        detail = inspection_detail(snapshot, 'commands', boundary)
        self.assertEqual(detail['selected_event_or_record']['command_batch_id'], boundary)
        self.assertIn('withheld', detail['linked_records']['origin_request_id']['unknown'])
        detail = inspection_detail(snapshot, 'requests', boundary)
        for key in ('readback_batch_ids', 'frame_batch_ids'):
            self.assertIn('withheld', detail['linked_records'][key][0]['unknown'])
        self.assertIn('withheld', detail['linked_records']['recovery_from_request']['unknown'])

    def test_unknown_task_boundary_disables_cross_record_links(self):
        state, task, _ = self.state()
        task['task_id'] = 'x' * 160
        snapshot = inspection_snapshot(state)
        self.assertIn('task.task_id', inspection_limits(snapshot)['identity_boundary_fields'])
        detail = inspection_detail(snapshot, 'commands', 'b1')
        self.assertIn('withheld', detail['linked_records']['origin_request_id']['unknown'])

    def test_shortened_text_metadata_survives_normalization_and_is_detached(self):
        snapshot = self.long_display()
        self.assertTrue(snapshot['available'])
        self.assertEqual(len(snapshot['shortened_fields']), 4)
        self.assertEqual(normalize_inspection(snapshot), snapshot)
        self.assertEqual(len(snapshot['task']['stop_reason']), 160)
        detail = inspection_detail(snapshot, 'commands', 'b1')
        detail['projection_limits']['shortened_fields'].clear()
        self.assertEqual(len(snapshot['shortened_fields']), 4)
        self.assertNotIn('PRIVATE', json.dumps(snapshot))

    def test_metadata_cannot_add_paths_id_claims_or_invalid_counts(self):
        for metadata in (None, {}, [], {'secret.path': 200}, {'task.task_id': 200},
                         {'task.stop_reason': True}, {'task.stop_reason': 160},
                         {'task.stop_reason': 1000000001}, {'collections.requests.0.model': '200'}):
            snapshot = self.long_display()
            snapshot['shortened_fields'] = metadata
            with self.subTest(metadata=metadata), self.assertRaises(ValueError):
                normalize_inspection(snapshot)

    def test_conflicting_known_source_lengths_rejected(self):
        snapshot = self.long_display()
        snapshot['task']['stop_reason'] = 'x' * 400
        with self.assertRaisesRegex(ValueError, 'Conflicting'):
            normalize_inspection(snapshot)

    def test_metadata_without_observed_shortening_is_not_invented(self):
        state, _, progress = self.state()
        progress['requests'][0]['model'] = 'x' * 160
        snapshot = inspection_snapshot(state)
        self.assertNotIn('shortened_fields', snapshot)
        self.assertEqual(normalize_inspection(snapshot), snapshot)

    def test_new_saved_history_roundtrip_and_duplicate_guard(self):
        with tempfile.TemporaryDirectory(prefix='aurora-inspection-limits-') as directory:
            store = ExecutionHistory(Path(directory) / 'history')
            snapshot = self.long_display()
            handle = 'a' * 32
            self.assertEqual(store.save(snapshot, handle=handle)['status'], 'saved')
            path = store.root / (handle + '.json')
            before = path.read_bytes()
            self.assertEqual(store.load(handle)['inspection'], snapshot)
            self.assertEqual(store.save(snapshot, handle=handle)['status'], 'already_saved')
            self.assertEqual(path.read_bytes(), before)

    def test_old_v1_history_bytes_and_checksum_remain_unchanged(self):
        # Explicit old-format fixture: no new fields and a possibly cropped ID.
        legacy = dict(schema='aurora_execution_inspector_v1', task=dict(task_id='t1', status='active'),
            mode='bounded', retention={}, collections=dict(events=[], commands=[dict(command_batch_id='x'*160)], requests=[]),
            display_omitted=dict(events=0, commands=0, requests=0), available=True, source_export=dict(timestamp=None))
        handle = 'b' * 32
        payload = dict(schema=HISTORY_SCHEMA, checkpoint_id=handle, saved_at_epoch=1000, inspection=legacy)
        canonical = lambda value: json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode()
        document = dict(payload, sha256=hashlib.sha256(canonical(payload)).hexdigest())
        with tempfile.TemporaryDirectory(prefix='aurora-inspection-legacy-') as directory:
            store = ExecutionHistory(Path(directory))
            path = Path(directory) / (handle + '.json')
            before = canonical(document); path.write_bytes(before)
            loaded = store.load(handle)['inspection']
            self.assertEqual({k:v for k,v in loaded.items() if k != 'notice'}, legacy)
            self.assertEqual(store.save(loaded, handle=handle)['status'], 'already_saved')
            self.assertEqual(path.read_bytes(), before)

    def test_recording_roundtrip_keeps_digest_and_duplicate_protection(self):
        controller = TaskContinuation(recording_capacity=4)
        controller.reserve(max_turns=10, max_seconds=60)
        batch = controller.peek_recording(limit=4)
        record = batch['records'][0]
        snapshot = self.long_display()
        snapshot['task']['task_id'] = record['task_id']
        record['inspection'] = snapshot
        normalized, data, digest = normalize_record(record)
        self.assertEqual(normalize_record(normalized)[1:], (data, digest))
        with tempfile.TemporaryDirectory(prefix='aurora-recording-limits-') as directory:
            store = RecordingStore(Path(directory))
            first = store.publish(batch['status'], [record])
            self.assertEqual(store.publish(batch['status'], [record]), first)
            loaded = store.record(first['session_id'], record['sequence'], expected_digest=digest)
            self.assertEqual(loaded['record'], normalized)
            self.assertEqual(loaded['digest'], digest)


if __name__ == '__main__':
    unittest.main()
