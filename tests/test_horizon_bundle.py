"""Dormant rich codec/view acceptance, including real create-only file publication."""
import copy
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import aurora_goal_store as tasks
import aurora_horizon_bundle as service
from aurora_horizon_identity import HORIZON_FIELDS, HorizonIdentityLedger, parse_identity_arguments
from aurora_horizon_provenance import make_write_evidence


class HorizonBundleTests(unittest.TestCase):
    def setUp(self):
        self.stores = {field: [f'{h} retained'] for h, field in HORIZON_FIELDS.items()}
        self.goal = tasks.Goal('Project objective', id=1)
        self.goals = tasks.encode_goals([self.goal], include_identity=True)
        ledger = HorizonIdentityLedger(self.stores)
        field = HORIZON_FIELDS['short']
        ledger.replace_stores(self.stores, {field: ['derived']}, evidence_by_field={field:
            make_write_evidence('hierarchy', 'hierarchy_sync', actor='synthetic308')})
        row = ledger.inspect(self.goals, 'short')['entries'][0]
        ledger.link(row['entry_id'], row['version'], self.goal.uid, self.goals)
        row = ledger.inspect(self.goals, 'short')['entries'][0]
        ledger.edit(self.stores, row['entry_id'], row['version'], 'corrected', evidence=
                    make_write_evidence('explicit', 'edit', actor='synthetic308'))
        self.task = dict(schema_version=tasks.PROVENANCE_TASK_SCHEMA,
            state=dict(self.stores, goals_list=self.goals, horizon_identity=ledger.export(),
                       hierarchical_tasks=[[{'description': f'level {i}'}] for i in range(6)]))
        self.near = service.new_extension_entry('corrected', goal_uid=self.goal.uid,
            evidence=make_write_evidence('explicit', 'replace', actor='synthetic308'))
        self.long = service.new_extension_entry('cross-session objective', goal_uid='a'*32)
        self.bundle = service.from_task_document(self.task, extension=service.create_extension(
            near=[self.near], extra_long=[self.long]))

    def test_full_collapsed_full_preserves_native_ids_duplicates_and_all_source_bytes(self):
        original = service.encode_bundle(self.bundle)
        full = service.project_bundle(self.bundle)
        collapsed = service.project_bundle(self.bundle, view='collapsed')
        again = service.project_bundle(self.bundle)
        self.assertEqual(again, full)
        self.assertEqual(service.encode_bundle(self.bundle), original)
        self.assertEqual(collapsed['source_version'], full['source_version'])
        near = next(r for r in collapsed['entries'] if r['native_horizon'] == 'near')
        self.assertEqual(near['display_horizon'], 'short')
        self.assertEqual(near['entry_id'], self.near['entry_id'])
        equal_text = [r for r in collapsed['entries'] if r['text'] == 'corrected']
        self.assertEqual(len(equal_text), 2)
        self.assertEqual(len({r['entry_id'] for r in equal_text}), 2)
        self.assertEqual([r['native_horizon'] for r in full['entries']], list(service.NATIVE_HORIZONS))

    def test_caps_and_pages_report_omissions_without_mutating_or_changing_identity(self):
        before = copy.deepcopy(self.bundle)
        result = service.project_bundle(self.bundle, view='collapsed', limits={'short': 1, 'long': 0}, offset=1, limit=1)
        self.assertEqual(result['entries'][0]['native_horizon'], 'near')
        self.assertEqual(result['omitted_by_cap']['short'], 1)
        self.assertEqual(result['omitted_by_cap']['long'], 1)
        self.assertEqual(result['omitted_by_cap']['extra_long'], 1)
        self.assertEqual((result['source_count'], result['eligible_count']), (6, 3))
        self.assertEqual((result['omitted_before'], result['omitted_after']), (1, 1))
        self.assertEqual(self.bundle, before)
        result['entries'][0]['provenance']['origin']['actor'] = 'external edit'
        self.assertEqual(self.bundle, before)
        empty = service.project_bundle(self.bundle, offset=1000)
        self.assertEqual(empty['entries'], [])
        self.assertEqual(empty['omitted_before'], 6)

    def test_missing_empty_legacy_and_nontext_are_not_fabricated_identity(self):
        original = {'goals_list': [], HORIZON_FIELDS['short']: [], HORIZON_FIELDS['long']: [{'legacy': 'value'}]}
        bundle = service.from_task_document(original)
        view = service.project_bundle(bundle)
        self.assertEqual(view['coverage']['immediate'], 'not_recorded')
        self.assertEqual(view['coverage']['short'], 'field_present')
        self.assertEqual(view['coverage']['near'], 'not_recorded')
        self.assertEqual(view['entries'][0]['text'], {'legacy': 'value'})
        self.assertFalse(view['entries'][0]['text_is_string'])
        self.assertIsNone(view['entries'][0]['entry_id'])
        self.assertEqual(bundle['task'], original)
        known = service.from_task_document(original, extension=service.create_extension(near=[]))
        self.assertEqual(service.project_bundle(known)['coverage']['near'], 'recorded')
        self.assertNotEqual(service.bundle_version(known), service.bundle_version(bundle))

    def test_link_status_and_correction_provenance_do_not_claim_outcome(self):
        view = service.project_bundle(self.bundle)
        by_h = {r['native_horizon']: r for r in view['entries']}
        self.assertEqual(by_h['near']['link_state'], 'resolved')
        self.assertEqual(by_h['extra_long']['link_state'], 'missing')
        self.assertEqual(by_h['immediate']['link_state'], 'unlinked')
        self.assertEqual(by_h['short']['provenance']['origin']['kind'], 'hierarchy')
        self.assertEqual(by_h['short']['provenance']['last_content_write']['kind'], 'explicit')
        self.assertNotIn('provenance', by_h['immediate'])

    def test_strict_selectors_and_limits_do_not_modify_legacy_commands(self):
        for alias in ['extra_long', 'extra-long', 'xlong', ' XLONG ']:
            self.assertEqual(service.normalize_horizon(alias), 'extra_long')
        for invalid in ['mid', 'xxlong', 2, None]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                service.normalize_horizon(invalid)
        with self.assertRaises(ValueError):
            parse_identity_arguments('APPEND_HORIZON', ['near', 'text'])
        for kwargs in [dict(view='unknown'), dict(limit=True), dict(limit=201), dict(offset=-1),
                       dict(limits={'near': -1}), dict(limits={'near': True}),
                       dict(limits={'extra_long': 1, 'xlong': 2}), dict(view='collapsed', limits={'near': 1})]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                service.project_bundle(self.bundle, **kwargs)

    def test_rich_file_roundtrip_preserves_all_six_horizons_and_full_hierarchy(self):
        before = copy.deepcopy(self.bundle)
        with tempfile.TemporaryDirectory(prefix='aurora-bundle-308-') as tmp:
            path = Path(tmp) / 'rich.json'
            result = service.write_bundle(path, self.bundle)
            loaded, file_hash = service.read_bundle(path)
            self.assertEqual(result['sha256'], file_hash)
            self.assertEqual(list(Path(tmp).iterdir()), [path])
            with self.assertRaises(ValueError):
                tasks.read_document(path)
        self.assertEqual(loaded, before)
        self.assertEqual(self.bundle, before)
        self.assertEqual(service.project_bundle(loaded), service.project_bundle(before))

    def test_mutating_inputs_or_returned_validation_does_not_mutate_original(self):
        task = copy.deepcopy(self.task)
        extension = service.create_extension(near=[self.near])
        bundle = service.from_task_document(task, extension=extension)
        before = copy.deepcopy(bundle)
        task['state']['hierarchical_tasks'].clear()
        extension['rows']['near'][0]['text'] = 'changed'
        result = service.validate_bundle(bundle)
        result['extension']['rows']['near'].clear()
        self.assertEqual(bundle, before)

    def test_duplicates_across_base_and_extension_or_native_buckets_reject(self):
        for existing in [self.near['entry_id'], self.bundle['task']['state']['horizon_identity']['rows'][HORIZON_FIELDS['short']][0]['entry_id']]:
            changed = copy.deepcopy(self.bundle)
            changed['extension']['rows']['extra_long'][0]['entry_id'] = existing
            with self.subTest(existing=existing), self.assertRaisesRegex(ValueError, 'unique'):
                service.validate_bundle(changed)

    def test_malformed_extension_is_rejected_before_any_file_publication(self):
        mutators = [
            lambda b: b.update(extra='unknown'),
            lambda b: b['extension']['coverage'].update(near='not_recorded'),
            lambda b: b['extension']['coverage'].update(near='guessed'),
            lambda b: b['extension']['rows']['near'][0].update(revision=True),
            lambda b: b['extension']['rows']['near'][0].update(text='  '),
            lambda b: b['extension']['rows']['near'][0].update(goal_uid='bad'),
            lambda b: b['extension']['rows']['near'][0].update(extra='field'),
            lambda b: b['extension']['rows']['near'][0].update(provenance={'origin': None}),
            lambda b: b['task']['state'].update(near_term_context=['unsupported']),
            lambda b: b['extension'].update(schema_version='unknown'),
        ]
        with tempfile.TemporaryDirectory(prefix='aurora-bundle-308-') as tmp:
            path = Path(tmp) / 'invalid.json'
            for mutate in mutators:
                changed = copy.deepcopy(self.bundle); mutate(changed)
                with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                    service.write_bundle(path, changed)
                self.assertFalse(path.exists())
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_size_row_and_json_bounds(self):
        raw = service.encode_bundle(self.bundle)
        with patch.object(service, 'MAX_BYTES', 128):
            with self.assertRaises(ValueError): service.decode_bundle(raw)
            with self.assertRaises(ValueError): service.encode_bundle(self.bundle)
        with patch.object(service, 'MAX_EXTENSION_ROWS', 1):
            with self.assertRaises(ValueError): service.validate_bundle(self.bundle)
        for invalid in [b'{"a":1,"a":2}', b'\xff', b'{', b'NaN', b'[]']:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                service.decode_bundle(invalid)
        raw = raw.replace(b'"revision": 1', b'"revision": NaN', 1)
        with self.assertRaises(ValueError): service.decode_bundle(raw)

    def test_new_rows_validate_before_returning_without_guessing_provenance(self):
        row = service.new_extension_entry('original text')
        self.assertNotIn('provenance', row)
        self.assertEqual(row['revision'], 1)
        for text in ['', '  ', 1]:
            with self.assertRaises(ValueError): service.new_extension_entry(text)
        with self.assertRaises(ValueError): service.new_extension_entry('x', goal_uid='bad')
        with self.assertRaises(ValueError):
            service.new_extension_entry('x', evidence=make_write_evidence('explicit', 'edit'))

    def test_old_export_matches_existing_codec_in_both_formats_and_reports_all_loss(self):
        before = copy.deepcopy(self.bundle)
        with tempfile.TemporaryDirectory(prefix='aurora-bundle-308-') as tmp:
            for kind in ['legacy', 'versioned']:
                with self.subTest(kind=kind):
                    preview = service.preview_task_export(self.bundle, format=kind)
                    expected = Path(tmp) / (kind + '-expected.json')
                    tasks.write_document(expected, self.task, format=kind)
                    self.assertEqual(preview['document'], json.loads(expected.read_text(encoding='utf-8')))
                    output = Path(tmp) / (kind + '-export.json')
                    result = service.export_task_document(output, self.bundle, expected_version=preview['source_version'], allow_loss=True, format=kind)
                    self.assertEqual(json.loads(output.read_text(encoding='utf-8')), preview['document'])
                    self.assertEqual(result['identity_omitted'], kind == 'legacy')
                    self.assertEqual(result['provenance_omitted'], kind == 'legacy')
                    self.assertEqual(result['extension_omitted']['near']['entry_ids'], [self.near['entry_id']])
                    self.assertEqual(result['extension_omitted']['extra_long']['count'], 1)
        self.assertEqual(self.bundle, before)

    def test_v1_and_v2_old_exports_preserve_their_existing_schema(self):
        plain = {'goals_list': [], HORIZON_FIELDS['short']: ['old']}
        stores = {f: [] for f in HORIZON_FIELDS.values()}; stores[HORIZON_FIELDS['short']] = ['old']
        identity = HorizonIdentityLedger(stores).export()
        with tempfile.TemporaryDirectory(prefix='aurora-bundle-308-') as tmp:
            for index, state in enumerate([plain, dict(plain, horizon_identity=identity)]):
                bundle = service.from_task_document(state)
                preview = service.preview_task_export(bundle)
                expected = Path(tmp) / f'{index}.json'
                tasks.write_document(expected, state)
                self.assertEqual(preview['document'], json.loads(expected.read_text(encoding='utf-8')))
                self.assertTrue(preview['lossy'])  # Unrecorded extension coverage is still omitted.

    def test_export_requires_exact_source_and_explicit_true_acknowledgement(self):
        version = service.bundle_version(self.bundle)
        with tempfile.TemporaryDirectory(prefix='aurora-bundle-308-') as tmp:
            path = Path(tmp) / 'old.json'
            for allow in [False, 1, 'yes', None]:
                with self.subTest(allow=allow), self.assertRaises(ValueError):
                    service.export_task_document(path, self.bundle, expected_version=version, allow_loss=allow)
            changed = copy.deepcopy(self.bundle)
            changed['extension']['rows']['near'][0]['text'] = 'new'
            with self.assertRaisesRegex(ValueError, 'changed'):
                service.export_task_document(path, changed, expected_version=version, allow_loss=True)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_existing_rich_or_unrelated_files_are_never_overwritten(self):
        with tempfile.TemporaryDirectory(prefix='aurora-bundle-308-') as tmp:
            path = Path(tmp) / 'rich.json'; service.write_bundle(path, self.bundle)
            raw = path.read_bytes()
            with self.assertRaises(service.BundleWriteError) as raised:
                service.write_bundle(path, self.bundle)
            self.assertEqual(raised.exception.commitment, 'not_created')
            with self.assertRaises(service.BundleWriteError):
                service.export_task_document(path, self.bundle, expected_version=service.bundle_version(self.bundle), allow_loss=True)
            self.assertEqual(path.read_bytes(), raw)
            path.write_bytes(b'unrelated malformed file')
            with self.assertRaises(service.BundleWriteError): service.write_bundle(path, self.bundle)
            self.assertEqual(path.read_bytes(), b'unrelated malformed file')
            self.assertEqual(list(Path(tmp).iterdir()), [path])

    def test_cancel_before_publication_and_prepare_failure_cleanup(self):
        with tempfile.TemporaryDirectory(prefix='aurora-bundle-308-') as tmp:
            path = Path(tmp) / 'cancel.json'
            calls = []
            def cancel():
                calls.append(1)
                if len(calls) == 3: raise RuntimeError('cancel after preparation')
            with self.assertRaisesRegex(RuntimeError, 'cancel after preparation'):
                service.write_bundle(path, self.bundle, check_cancel=cancel)
            self.assertEqual(list(Path(tmp).iterdir()), [])
            with patch.object(service.os, 'fsync', side_effect=OSError('fixture fsync')):
                with self.assertRaises(OSError): service.write_bundle(path, self.bundle)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_link_failure_does_not_fall_back_to_overwriting_or_leak_temp(self):
        with tempfile.TemporaryDirectory(prefix='aurora-bundle-308-') as tmp:
            path = Path(tmp) / 'unsupported.json'
            with patch.object(service.os, 'link', side_effect=OSError('unsupported')), \
                 patch.object(service.os, 'replace', side_effect=AssertionError('no overwrite fallback')):
                with self.assertRaises(service.BundleWriteError) as raised:
                    service.write_bundle(path, self.bundle)
            self.assertEqual(raised.exception.commitment, 'unknown')
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_lost_link_ack_is_uncertain_and_existing_document_remains_on_retry(self):
        link = os.link
        def commit_then_fail(src, dst):
            link(src, dst)
            raise OSError('lost acknowledgement')
        with tempfile.TemporaryDirectory(prefix='aurora-bundle-308-') as tmp:
            path = Path(tmp) / 'uncertain.json'
            with patch.object(service.os, 'link', side_effect=commit_then_fail):
                with self.assertRaises(service.BundleWriteError) as raised: service.write_bundle(path, self.bundle)
            self.assertEqual(raised.exception.commitment, 'unknown')
            self.assertEqual(service.read_bundle(path)[0], self.bundle)
            with self.assertRaises(service.BundleWriteError) as raised: service.write_bundle(path, self.bundle)
            self.assertEqual(raised.exception.commitment, 'not_created')
            self.assertEqual(list(Path(tmp).iterdir()), [path])

    def test_cancel_after_commit_does_not_turn_created_receipt_into_failure(self):
        link = os.link; cancelled = []
        def commit(src, dst):
            link(src, dst); cancelled.append(True)
        def check():
            if cancelled: raise RuntimeError('late cancellation')
        with tempfile.TemporaryDirectory(prefix='aurora-bundle-308-') as tmp:
            with patch.object(service.os, 'link', side_effect=commit):
                result = service.write_bundle(Path(tmp)/'done.json', self.bundle, check_cancel=check)
            self.assertEqual(result['publication'], 'created')

    def test_cleanup_failure_is_reported_without_disguising_created_file(self):
        unlink = Path.unlink
        def fail_temp(path, *args, **kwargs):
            if path.name.startswith('.aurora-horizon-'): raise OSError('cleanup denied')
            return unlink(path, *args, **kwargs)
        with tempfile.TemporaryDirectory(prefix='aurora-bundle-308-') as tmp:
            with patch.object(Path, 'unlink', fail_temp):
                result = service.write_bundle(Path(tmp)/'created.json', self.bundle)
            self.assertEqual(result['publication'], 'created')
            self.assertEqual(result['cleanup_warning'], 'OSError')
            leftover = Path(result['cleanup_path'])
            self.assertEqual(leftover.parent, Path(tmp))
            self.assertTrue(leftover.exists())
            leftover.unlink()  # Only the exact test-owned link, after restoring unlink.

    def test_two_competing_creates_have_one_winner_and_no_replacement(self):
        barrier = threading.Barrier(2); results=[]; failures=[]
        with tempfile.TemporaryDirectory(prefix='aurora-bundle-308-') as tmp:
            path = Path(tmp)/'race.json'
            def publish(bundle):
                try:
                    barrier.wait(timeout=5)
                    results.append(service.write_bundle(path, bundle))
                except Exception as error: failures.append(error)
            changed = copy.deepcopy(self.bundle); changed['extension']['rows']['near'][0]['text']='other'
            threads=[threading.Thread(target=publish,args=(b,)) for b in [self.bundle,changed]]
            for thread in threads: thread.start()
            for thread in threads: thread.join(10)
            self.assertTrue(all(not t.is_alive() for t in threads))
            self.assertEqual(len(results),1);self.assertEqual(len(failures),1)
            self.assertIsInstance(failures[0],service.BundleWriteError)
            self.assertEqual(failures[0].commitment,'not_created')
            loaded,_=service.read_bundle(path)
            self.assertIn(loaded,[self.bundle,changed])
            self.assertEqual(list(Path(tmp).iterdir()),[path])


if __name__ == '__main__':
    unittest.main()
