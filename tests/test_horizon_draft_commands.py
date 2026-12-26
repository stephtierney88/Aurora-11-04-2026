"""Strict wire decoding, historical display coverage and real locked handler."""
import ast
import base64
import copy
import json
import threading
import unittest
from unittest.mock import patch

import test_horizon_preservation_draft as draft_fixture
import test_horizon_hierarchy_publication as runtime_fixture
from aurora_horizon_draft import build_horizon_preservation_draft, SELECTION_SCHEMA
from aurora_horizon_draft_commands import (COMMAND, VIEW_SCHEMA, MAX_TOKEN_CHARS,
    parse_draft_arguments, encode_preservation_draft_command, preservation_draft_view)
from aurora_command_contracts import (validate_command_arguments, describe_command_contract,
    reviewed_command_description, command_failure_stops_batch)
from aurora_horizon_preview import build_horizon_refresh_preview
from aurora_horizon_identity import HORIZON_FIELDS, HorizonIdentityLedger, parse_identity_arguments
from aurora_goal_store import MEMORY_RESULT_SCHEMA
from aurora_runtime_work import WorkCancelled


def arguments(selection, **page):
    return encode_preservation_draft_command(selection, **page).split('(', 1)[1][:-1].split(',')


class DraftWireTests(unittest.TestCase):
    def setUp(self):
        self.base = draft_fixture.PreservationDraftTests(); self.base.setUp()
        self.selection = self.base.selection()

    def token(self, text):
        return base64.urlsafe_b64encode(text.encode()).decode().rstrip('=')

    def test_exact_roundtrip_and_reviewed_discovery(self):
        args = arguments(self.selection, offset=2, limit=3)
        self.assertEqual(parse_draft_arguments(args), dict(selection=self.selection, offset=2, limit=3))
        validate_command_arguments(COMMAND, args)
        self.assertEqual(describe_command_contract(COMMAND)['parameter_validation'], 'pre_dispatch')
        self.assertIn('selection_json_base64url', reviewed_command_description(COMMAND)['signature'])
        self.assertTrue(command_failure_stops_batch(COMMAND))

    def test_malformed_tokens_duplicate_keys_and_nonfinite_json_reject(self):
        raw = json.dumps(self.selection)
        for value in ['?', 'x' * (MAX_TOKEN_CHARS+1), self.token('[]'), self.token('{'),
                      self.token('{"x":1,"x":2}'), self.token('{"x":NaN}'),
                      self.token(raw.replace('"action": "retain"', '"action": "retain", "action": "remove"'))]:
            with self.subTest(value=value[:20]), self.assertRaises(ValueError):
                parse_draft_arguments([value])

    def test_no_source_bodies_paths_or_unknown_options(self):
        for key in ['source', 'projection', 'ledger', 'apply', 'path']:
            value = dict(self.selection, **{key: 'untrusted'})
            with self.subTest(key=key), self.assertRaises(ValueError):
                parse_draft_arguments([self.token(json.dumps(value))])
        with self.assertRaises(ValueError): parse_draft_arguments(['C:/memory.json'])

    def test_bad_pages_and_arity_fail_before_execution(self):
        token = arguments(self.selection)[0]
        for args in [[], [token, '0', '1', 'extra'], [token, '-1'], [token, '201'],
                     [token, '0', '0'], [token, '0', '21'], [token, '0', '1.0'], [token, True]]:
            with self.subTest(args=args[1:]), self.assertRaises(ValueError): validate_command_arguments(COMMAND, args)
        for page in [dict(offset=True), dict(limit=True), dict(limit=21)]:
            with self.assertRaises(ValueError): encode_preservation_draft_command(self.selection, **page)

    def test_token_padding_is_optional_but_decoded_byte_limit_is_real(self):
        token = arguments(self.selection)[0]
        self.assertEqual(parse_draft_arguments([token + '=' * (-len(token)%4)])['selection'], self.selection)
        with patch('aurora_horizon_draft_commands.MAX_SELECTION_BYTES', 8), self.assertRaises(ValueError):
            parse_draft_arguments([token])
        with patch('aurora_horizon_draft_commands.MAX_TOKEN_CHARS', 8), self.assertRaises(ValueError):
            encode_preservation_draft_command(self.selection)

    def test_display_page_omissions_and_digest_are_independent_of_page(self):
        draft = self.base.draft(); before = copy.deepcopy(draft)
        first = preservation_draft_view(draft, limit=1)
        second = preservation_draft_view(draft, offset=1, limit=1)
        self.assertEqual(first['schema_version'], VIEW_SCHEMA)
        self.assertEqual(first['draft_digest'], second['draft_digest'])
        self.assertEqual(first['total'], 2); self.assertEqual(first['omitted_after'], 1)
        self.assertEqual(second['omitted_before'], 1)
        self.assertFalse(first['apply_supported']); self.assertFalse(first['draft_persisted'])
        self.assertNotIn('selection', first)
        first['entries'][0]['text'] = 'display edit'
        self.assertEqual(draft, before)
        self.assertEqual(preservation_draft_view(draft, offset=200)['entries'], [])

    def test_long_full_text_is_shortened_only_in_display_with_hash(self):
        b = self.base.base
        b.stores[draft_fixture.FIELD][1] = 'z' * 1100
        b.ledger.rows[draft_fixture.FIELD][1]['text'] = b.stores[draft_fixture.FIELD][1]
        draft = self.base.draft(); view = preservation_draft_view(draft)
        row = view['entries'][0]
        self.assertEqual(row['text_chars'], 1100); self.assertEqual(len(row['text']), 500)
        self.assertTrue(row['text_truncated']); self.assertEqual(view['shortened_entries'], 1)
        self.assertEqual(draft['horizons']['immediate']['entries'][0]['entry']['text'], 'z'*1100)
        self.assertEqual(len(row['text_sha256']), 64)

    def test_display_capacity_failure_returns_no_truncated_structured_page(self):
        with patch('aurora_horizon_draft_commands.MAX_VIEW_BYTES', 100), self.assertRaises(ValueError):
            preservation_draft_view(self.base.draft())


class RuntimeDraftTests(unittest.TestCase):
    def setUp(self):
        self.base = runtime_fixture.HierarchyPublicationTests(); self.base.setUp()
        self.s = self.base.s; self.results = []
        self.s.update(build_horizon_refresh_preview=build_horizon_refresh_preview,
            build_horizon_preservation_draft=build_horizon_preservation_draft,
            parse_identity_arguments=parse_identity_arguments, parse_draft_arguments=parse_draft_arguments,
            preservation_draft_view=preservation_draft_view, MEMORY_RESULT_SCHEMA=MEMORY_RESULT_SCHEMA,
            WorkCancelled=WorkCancelled, set_runtime_value=lambda key,value:self.results.append(value),
            display_message=lambda *a:None)
        exec(compile(ast.Module(body=[runtime_fixture.FUNCTIONS[name] for name in
            ['preview_horizon_refresh_command','draft_horizon_refresh_command']], type_ignores=[]), 'aurora2.py', 'exec'), self.s)
        self.s['parse_hierarchical_tasks'](self.base.text())
        self.base.state.horizon_identity = HorizonIdentityLedger(self.base.stores)

    def selection(self):
        preview = self.s['preview_horizon_refresh_command'](['immediate'], True)['readback']
        current = [r for r in preview['entries'] if r['kind']=='current']
        incoming = [r for r in preview['entries'] if r['kind']=='incoming']
        return dict(schema_version=SELECTION_SCHEMA, snapshot_version=preview['snapshot_version'], horizons={
            'immediate': dict(current=[dict(entry_id=r['entry_id'],entry_version=r['entry_version'],action='retain') for r in current],
                incoming=[dict(index=r['candidate_index'],action='include') for r in incoming],
                acknowledge=preview['preservation_review']['horizons']['immediate']['reasons'])})

    def run_draft(self, selection=None):
        return self.s['draft_horizon_refresh_command'](arguments(selection or self.selection()), False)

    def test_runtime_owns_snapshot_and_holds_both_locks_through_build(self):
        before = self.base.snapshot(); seen = []
        def wrapped(*args, **kwargs):
            seen.append((self.s['SETTINGS_TRANSACTION_LOCK']._is_owned(), self.s['GOAL_LOCK']._is_owned()))
            return build_horizon_preservation_draft(*args, **kwargs)
        self.s['build_horizon_preservation_draft'] = wrapped
        result = self.run_draft()
        self.assertTrue(result['success'], result); self.assertFalse(result['changed'])
        self.assertEqual(result['actor'], 'model:fixture'); self.assertEqual(seen, [(True,True)])
        self.assertEqual(self.base.snapshot(), before)
        self.assertEqual(self.results[-1], result)

    def test_stale_source_or_entry_never_emits_successful_readback(self):
        selection = self.selection(); self.base.hierarchy[0][0]['notes'] = 'changed'
        before = self.base.snapshot(); result = self.run_draft(selection)
        self.assertFalse(result['success']); self.assertNotIn('readback', result)
        self.assertEqual(self.base.snapshot(), before)

    def test_source_edit_while_waiting_for_goal_lock_rejects_old_selection(self):
        selection = self.selection(); started = threading.Event(); results = []
        def worker():
            started.set(); results.append(self.run_draft(selection))
        with self.s['GOAL_LOCK']:
            thread = threading.Thread(target=worker); thread.start()
            self.assertTrue(started.wait(1))
            self.base.hierarchy[0][0]['notes'] = 'changed before snapshot'
        thread.join(2); self.assertFalse(thread.is_alive())
        self.assertFalse(results[0]['success']); self.assertNotIn('readback', results[0])

    def test_missing_ledger_is_not_created_even_on_failure(self):
        selection = self.selection(); del self.base.state.horizon_identity
        before = self.base.snapshot()
        with patch('aurora_horizon_identity.uuid.uuid4', side_effect=AssertionError('no IDs')):
            result = self.run_draft(selection)
        self.assertFalse(result['success']); self.assertFalse(hasattr(self.base.state,'horizon_identity'))
        self.assertEqual(self.base.snapshot(), before)

    def test_cancel_after_render_discards_readback_without_mutation(self):
        selection = self.selection(); before = self.base.snapshot()
        def cancel(*args, **kwargs):
            result = preservation_draft_view(*args, **kwargs); self.base.work.cancel('after display'); return result
        self.s['preservation_draft_view'] = cancel
        with self.base.work.scope(): result = self.run_draft(selection)
        self.assertFalse(result['success']); self.assertTrue(result['cancelled']); self.assertNotIn('readback', result)
        self.assertEqual(self.base.snapshot(), before)

    def test_display_failure_preserves_memory_and_reports_failed_receipt(self):
        before = self.base.snapshot()
        with patch('aurora_horizon_draft_commands.MAX_VIEW_BYTES', 10): result = self.run_draft()
        self.assertFalse(result['success']); self.assertNotIn('readback', result)
        self.assertEqual(self.base.snapshot(), before)

    def test_no_schema_or_source_body_injection_through_direct_handler(self):
        selection = self.selection(); selection['source'] = {'fake':'authoritative'}
        token = base64.urlsafe_b64encode(json.dumps(selection).encode()).decode()
        before = self.base.snapshot(); result = self.s['draft_horizon_refresh_command']([token], True)
        self.assertFalse(result['success']); self.assertEqual(self.base.snapshot(), before)


if __name__ == '__main__': unittest.main()
