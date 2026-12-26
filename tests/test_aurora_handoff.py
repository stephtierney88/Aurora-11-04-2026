"""Handoff file/command/selection contracts, without importing native runtime I/O."""
import ast
import copy
import datetime
import hashlib
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import aurora_history_controls as history
import test_aurora_command_ingress as ingress
import test_aurora_history_controls as history_tests


class HandoffTests(unittest.TestCase):
    def setUp(self):
        self.fixture = history_tests.HistoryRuntimeTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        directory = tempfile.TemporaryDirectory(prefix='aurora-handoff-')
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.scope = s = self.fixture.scope
        self.store = self.fixture.store
        s.update({name: getattr(history, name) for name in
                  ['prompt_history_entry', 'read_handoff_source', 'handoff_duplicate']})
        s.update(os=os, logging_folder=str(self.directory), MAX_TEXT_CONTEXT_MESSAGES=20,
                 MAX_IMAGE_CONTEXT_MESSAGES=2, IMPORTANT_HISTORY_EXEMPTIONS={'Pinned','Init','Handoff','Special'},
                 HISTORY_CONTEXT_READ_STATE_SCHEMA_VERSION='fixture',
                 current_history_actor=lambda: 'fixture-model',
                 get_runtime_mode_summary=lambda: 'fixture paused', get_auth_status_summary=lambda: 'fixture no credentials',
                 build_agent_state_snapshot=lambda: 'Goal: deliver parcel. Notes: café / ポケモン',
                 normalize_text_content=lambda value: value.get('text','') if isinstance(value,dict) else str(value or ''))
        names = '''retrieve_and_add_handoff retrieve_handoff_command check_previous_handoff_command
            resolve_handoff_path find_previous_handoff_path build_handoff_summary_text save_handoff_summary save_handoff_command
            _select_recent_prompt_history_from_store _history_context_content_type _build_history_context_read_state
            build_recent_history_messages'''.split()
        exec(compile(ast.Module(body=[ingress.FUNCTIONS[name] for name in names], type_ignores=[]), 'runtime-handoff', 'exec'), s)
        s['command_dispatch'].update(RETRIEVE_HANDOFF=s['retrieve_handoff_command'],
                                     CHECK_PREVIOUS_HANDOFF=s['check_previous_handoff_command'],
                                     SAVE_HANDOFF=s['save_handoff_command'])

    def write(self, text='A local continuity brief.', name='handoff.txt'):
        path = self.directory / name
        path.write_text(text, encoding='utf-8')
        return path

    def result(self, command):
        return self.fixture.result(command)

    def test_save_load_utf8_round_trip_and_provenance(self):
        path, text = self.scope['save_handoff_summary']('new folder/round trip.txt')
        original = Path(path).read_bytes()
        result = self.result('RETRIEVE_HANDOFF(new folder/round trip.txt)')
        self.assertTrue(result['success'], result)
        self.assertEqual(result['added_count'], 1)
        self.assertEqual(result['source']['sha256'], hashlib.sha256(original).hexdigest())
        entry = self.store[-1]
        self.assertEqual(entry['Exemption'], 'Handoff')
        self.assertEqual(entry['created_by'], 'operator')
        self.assertEqual(entry['message_id'], result['added_message_ids'][0])
        self.assertTrue(datetime.datetime.fromisoformat(entry['timestamp_iso']).tzinfo)
        self.assertIn(text, entry['content']['text'])
        selected = self.scope['_select_recent_prompt_history_from_store'](self.store)
        packed = self.scope['build_recent_history_messages'](selected)
        self.assertIn(text, packed[-1]['content'])
        self.assertEqual(Path(path).read_bytes(), original)

    def test_repeated_import_is_exact_noop_and_keeps_legacy_prefix_suppression(self):
        path = self.write('Brief plus further detail')
        first = self.result(f'RETRIEVE_HANDOFF({path})')
        before = copy.deepcopy(self.store)
        again = self.result(f'RETRIEVE_HANDOFF({path})')
        self.assertTrue(again['duplicate_suppressed'])
        self.assertEqual(again['duplicate_message_id'], first['added_message_ids'][0])
        self.assertFalse(again['model_work_cancelled'])
        self.assertEqual(again['before_version'], again['after_version'])
        self.assertEqual(self.store, before)
        path.write_text('Brief', encoding='utf-8')
        self.assertTrue(self.result(f'RETRIEVE_HANDOFF({path})')['duplicate_suppressed'])

    def test_changed_file_is_new_content_and_edited_text_does_not_false_dedup(self):
        path = self.write('First version')
        self.result(f'RETRIEVE_HANDOFF({path})')
        path.write_text('Second version', encoding='utf-8')
        self.assertEqual(self.result(f'RETRIEVE_HANDOFF({path})')['added_count'], 1)
        self.store[-1]['content']['text'] = 'Edited by operator'
        self.assertEqual(self.result(f'RETRIEVE_HANDOFF({path})')['added_count'], 1)

    def test_legacy_string_duplicate_remains_unchanged_and_readable(self):
        path = self.write('old text')
        self.store.append(dict(role='assistant', content='Pinned Handoff context: old text', message_id='a'*32))
        original = copy.deepcopy(self.store)
        result = self.result(f'RETRIEVE_HANDOFF({path})')
        self.assertTrue(result['duplicate_suppressed'])
        self.assertEqual(self.store, original)
        state = self.scope['_build_history_context_read_state']()
        self.assertEqual(state['selected_text_count'], 1)
        self.assertEqual(state['important_text_selected_count'], 1)
        self.assertIs(state['history_store'][0], state['recent_prompt_history'][0])
        packed = self.scope['build_recent_history_messages'](state['recent_prompt_history'])
        self.assertEqual(packed, [{'role':'assistant','content':'Pinned Handoff context: old text'}])
        self.assertNotIn('timestamp', state['history_store'][0])
        self.assertEqual(self.store, original)

    def test_recent_cap_clear_and_important_decay_remain_separate(self):
        self.result(f'RETRIEVE_HANDOFF({self.write()})')
        entry = copy.deepcopy(self.store[-1])
        self.store.append(history_tests.row('newer', timestamp='2099-01-01 00:00:00'))
        self.scope['MAX_TEXT_CONTEXT_MESSAGES'] = 1
        self.assertEqual(len(self.scope['_select_recent_prompt_history_from_store'](self.store)), 1)
        self.assertNotIn(entry, self.scope['_select_recent_prompt_history_from_store'](self.store))
        self.result('CLEAR_NONPIN()')
        self.assertEqual(self.store, [entry])
        self.scope['IMGS_DECAY'] = 1
        self.store[0].update(timestamp='2000-01-01 00:00:00', timestamp_iso='2000-01-01T00:00:00+00:00')
        self.scope['update_chat_history']('user', 'trigger legacy decay')
        self.assertFalse(any(r.get('Exemption')=='Handoff' for r in self.store))

    def test_explicit_import_keeps_legacy_storage_gate_behavior(self):
        self.scope.update(enable_important_messages=False, ADD_IMSGS_TO_HISTORY=False,
                          enable_unimportant_messages=False, ADD_UMSGS_TO_HISTORY=False)
        result = self.result(f'RETRIEVE_HANDOFF({self.write()})')
        self.assertTrue(result['success'])
        self.assertEqual(result['added_count'], 1)

    def test_yesterday_lookup_previous_noop_and_legacy_callable(self):
        self.assertTrue(self.result('CHECK_PREVIOUS_HANDOFF()')['success'])
        self.assertFalse(self.result('RETRIEVE_HANDOFF()')['success'])
        yesterday = datetime.date.today() - datetime.timedelta(days=1)
        path = self.write(name=f'Handoff_{yesterday:%Y-%m-%d}.txt')
        self.assertEqual(self.result('RETRIEVE_HANDOFF()')['added_count'], 1)
        self.assertTrue(self.result('CHECK_PREVIOUS_HANDOFF()')['duplicate_suppressed'])
        self.assertTrue(self.scope['retrieve_and_add_handoff'](str(path))['duplicate_suppressed'])
        self.result('CLEAR_HANDOFF()')
        self.assertEqual(self.store, [])

    def test_bad_read_does_not_append_and_stops_batch(self):
        for path in [self.directory/'missing.txt', self.directory, self.write(' \n\t', 'empty.txt')]:
            outcome = self.fixture.run_command(f'RETRIEVE_HANDOFF({path}); PIN(should not execute)')
            self.assertFalse(outcome['success'])
            self.assertEqual(self.store, [])
            self.assertTrue(outcome['blocked_commands'])
        for command in ['RETRIEVE_HANDOFF(a,b)', 'CHECK_PREVIOUS_HANDOFF(extra)']:
            self.assertFalse(self.fixture.run_command('PIN(also blocked); '+command)['success'])
            self.assertEqual(self.store, [])

    def test_host_encoded_legacy_and_utf8_bom(self):
        path = self.write()
        path.write_bytes('legacy café'.encode('cp1252'))
        with patch.object(history.locale, 'getpreferredencoding', return_value='cp1252'):
            text, source = history.read_handoff_source(path)
        self.assertEqual(text, 'legacy café')
        self.assertEqual(source['encoding'], 'cp1252')
        path.write_bytes('UTF-8 ポケモン'.encode('utf-8-sig'))
        self.assertEqual(history.read_handoff_source(path)[0], 'UTF-8 ポケモン')
        path.write_bytes(b'\x81\xff')
        with patch.object(history.locale, 'getpreferredencoding', return_value='utf-8'):
            with self.assertRaises(UnicodeError): history.read_handoff_source(path)

    def test_file_changed_during_read_refuses_publication(self):
        path = self.write('original')
        with patch.object(history.os, 'fstat', side_effect=[
            SimpleNamespace(st_size=8,st_mtime_ns=1), SimpleNamespace(st_size=8,st_mtime_ns=2)]):
            result = self.result(f'RETRIEVE_HANDOFF({path})')
        self.assertFalse(result['success'])
        self.assertIn('changed while reading',result['reason'])
        self.assertEqual(self.store, [])

    def test_new_import_invalidates_provider_history_but_duplicate_does_not(self):
        self.fixture.provider_state.update(previous_response_id='fixture-response',status='ready')
        path = self.write()
        first = self.result(f'RETRIEVE_HANDOFF({path})')
        self.assertTrue(first['responses_invalidated'])
        self.assertEqual(len(self.fixture.invalidations), 1)
        again = self.result(f'RETRIEVE_HANDOFF({path})')
        self.assertTrue(again['duplicate_suppressed'])
        self.assertFalse(again['responses_invalidated'])
        self.assertEqual(len(self.fixture.invalidations), 1)

    def test_explicit_selected_legacy_projection_preserves_identity(self):
        legacy = dict(role='assistant',content='Pinned Handoff context: selected',message_id='c'*32)
        self.store.extend([legacy,legacy])
        state = self.scope['_build_history_context_read_state'](recent_prompt_history=[legacy])
        self.assertEqual(len(state['history_store']),2)
        self.assertIs(state['history_store'][0],state['recent_prompt_history'][0])
        self.assertIs(state['history_store'][1],state['recent_prompt_history'][0])
        self.assertIsInstance(legacy['content'],str)

    def test_cancel_after_read_prevents_commit(self):
        path = self.write()
        def read_then_cancel(path):
            value = history.read_handoff_source(path)
            self.scope['COMMAND_WORK'].cancel('fixture cancelled read')
            return value
        self.scope['read_handoff_source'] = read_then_cancel
        result = self.result(f'RETRIEVE_HANDOFF({path})')
        self.assertFalse(result['success'])
        self.assertTrue(result['cancelled'])
        self.assertFalse(result['model_work_cancelled'])
        self.assertEqual(self.store, [])

    def test_provider_invalidation_failure_has_no_import(self):
        self.scope['invalidate_responses_history'] = lambda *a, **k: (_ for _ in ()).throw(RuntimeError('fixture failure'))
        result = self.result(f'RETRIEVE_HANDOFF({self.write()})')
        self.assertFalse(result['success'])
        self.assertEqual(result['effect_status'], 'uncertain')
        self.assertEqual(result['added_count'], 0)
        self.assertEqual(self.store, [])

    def test_cancellation_at_publish_restores_state(self):
        def invalidate(*a, **k):
            self.scope['COMMAND_WORK'].cancel('fixture cancellation at publication')
            return False
        self.scope['invalidate_responses_history'] = invalidate
        result = self.result(f'RETRIEVE_HANDOFF({self.write()})')
        self.assertFalse(result['success'])
        self.assertTrue(result['cancelled'])
        self.assertEqual(result['added_message_ids'], [])
        self.assertEqual(self.store, [])

    def test_concurrent_imports_reserve_one_row(self):
        path = self.write()
        results = []
        def load(): results.append(self.scope['execute_history_command']('RETRIEVE_HANDOFF', [str(path)]))
        workers = [threading.Thread(target=load) for _ in range(4)]
        for worker in workers: worker.start()
        for worker in workers:
            worker.join(3)
            self.assertFalse(worker.is_alive())
        self.assertEqual(len(results), 4)
        self.assertTrue(all(r['success'] for r in results))
        self.assertEqual(sum(r['added_count'] for r in results), 1)
        self.assertEqual(sum(bool(r.get('duplicate_suppressed')) for r in results), 3)
        self.assertEqual(len(self.store), 1)


if __name__ == '__main__': unittest.main()
