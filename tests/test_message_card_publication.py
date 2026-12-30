"""Guarded card freeze/publication; no runtime import, provider, capture or input."""
import ast
import base64
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import aurora_message_card_publication as cards
from aurora_control_plane import MutationAdmissionJournal
from aurora_delivery_receipts import bind_response_origin, RESPONSE_ORIGIN_SCHEMA
from aurora_message_card_reads import inspect_or_read
from aurora_runtime_work import CancellationDomain, WorkCancelled
from aurora_task_continuation import TaskContinuation
import aurora_transcript_runtime as transcript


def encode(value):
    return base64.urlsafe_b64encode(json.dumps(value, ensure_ascii=False).encode()).decode().rstrip('=')


class CardPublicationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='aurora-card-publication-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.rows = [dict(message_id='message-one', role='assistant', content={'type':'text','text':'Original 🙂 response'},
                         pinned=True, importance=6, relevance=8, Exemption='None')]
        self.original = deepcopy(self.rows)
        self.calls = []
        self.journal = MutationAdmissionJournal(self.root, session_id='fixture-one')
        self.controller = TaskContinuation()
        self.controller.reserve(max_turns=20, max_seconds=120)
        self.task_id = self.controller.snapshot()['task_id']
        self.request_id = 'turn-'+'a'*32
        self.delivery = NS(task_id=self.task_id, inference_request_id=self.request_id, model='fixture-model')
        self.controller.record_request_progress(self.delivery, 'responded')
        self.rt = NS(script_directory=str(self.root), HISTORY_LOCK=threading.RLock(),
            get_chat_history_store=lambda:self.rows, TASK_CONTINUATION=self.controller,
            get_mutation_admission_journal=lambda:self.journal,
            COMMAND_WORK=CancellationDomain(), WorkCancelled=WorkCancelled,
            current_history_actor=lambda:'model:fixture-model', TRANSCRIPT_MODE='legacy',
            require_runtime_setting_unlocked=lambda *a:None, sanitize_sensitive_payload=deepcopy,
            display_message=lambda *a:self.calls.append(a), publish_command_discovery=lambda *a:None,
            READBACK_SCOPE='reviewed', TASK_CONTINUATION_MODE='bounded', runtime_state={},
            ensure_message_ids=lambda rows:None)
        self.rt.publish_chat_history=lambda proposed, operation, **kw:transcript.publish(self.rt, proposed, operation, **kw)

    def origin(self):
        self.rows[:] = bind_response_origin(self.rows, dict(schema=RESPONSE_ORIGIN_SCHEMA,
            inference_request_id=self.request_id, task_id=self.task_id, request_phase='responded', request_started=True))

    def entry(self, identity='batch1', **extra):
        return dict(task_id=self.task_id, inference_request_id=self.request_id, command_batch_id=identity,
                    prepared_commands=[('private-argument', 'SHOW_RUNTIME', [])], **extra)

    def receipt(self, identity='batch1', **extra):
        return dict(self.entry(identity), receipt_id='receipt-'+identity, status='processed', **extra)

    def freeze(self, scope='message'):
        revision = inspect_or_read(self.rows, ['message-one'])['revision']
        return cards.freeze(self.rt, dict(message_id='message-one', revision=revision, scope=scope), lambda:None)

    def options(self, frozen, metadata=None, identity='pub-one'):
        return cards.parse_arguments('PUBLISH_MESSAGE_CARD', [frozen['freeze_id'], identity,
            encode(metadata or dict(description='Short outcome', summary='Result; unresolved items remain.', preferred_view='summary'))])

    def publish(self, options):
        return cards.publish(self.rt, options, False, lambda:None)

    def test_freeze_is_immutable_detached_and_idempotent(self):
        frozen = self.freeze(); again = self.freeze()
        self.assertEqual(frozen, again); self.assertEqual(self.rows, self.original)
        saved = cards._read(self.root/'aurora_message_cards', frozen['freeze_id'])
        self.assertEqual(saved['evidence']['source'], self.rows[0])
        saved['evidence']['source']['content']['text'] = 'Changed'
        self.assertNotEqual(cards._read(self.root/'aurora_message_cards', frozen['freeze_id']), saved)

    def test_message_scope_is_explicit_and_untracked_is_not_task_completion(self):
        with self.assertRaisesRegex(ValueError, 'origin'):
            self.freeze('response_commands')
        frozen = self.freeze()
        self.assertEqual(frozen['task_completion'], 'not_established')
        self.assertIsNone(frozen['command_completion'])

    def test_open_pending_children_and_incomplete_evidence_cannot_freeze_command_scope(self):
        self.origin()
        with self.controller.response_command_scope(self.delivery):
            with self.assertRaisesRegex(ValueError, 'outstanding'):
                self.freeze('response_commands')
            self.controller.record_command_admission(self.entry())
            self.controller.record_command_admission(self.entry('child', parent_command_batch_id='batch1'))
            self.controller.record_command(self.receipt())
        with self.assertRaisesRegex(ValueError, 'outstanding'):
            self.freeze('response_commands')
        self.controller.record_command(self.receipt('child'))
        frozen = self.freeze('response_commands')
        self.assertEqual(frozen['command_completion']['child_batch_count'], 1)
        self.controller._accounting['capacity_exceeded'] = True
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            self.freeze('response_commands')

    def test_held_failed_rejected_and_suppressed_are_retained_without_success_claim(self):
        self.origin()
        with self.controller.response_command_scope(self.delivery):
            self.controller.record_command_admission(self.entry())
            self.controller.record_command(dict(self.receipt(), status='failed'))
            self.controller.record_response_proposals(self.task_id, self.request_id, 'proposal-'+'b'*32,
                dict(executed_count=1, held_count=1, rejected_count=1, suppressed_count=2,
                     held_commands=[dict(pending_id='pending-one')]))
        frozen = self.freeze('response_commands')
        self.assertEqual(frozen['command_completion']['proposals']['held_count'], 1)
        result = self.publish(self.options(frozen))
        self.assertTrue(result['success']); self.assertEqual(result['task_completion'], 'not_established')
        source = cards._read(self.root/'aurora_message_cards', frozen['freeze_id'])['evidence']
        self.assertEqual(source['command_evidence']['batches'][0]['receipt_status'], 'failed')
        self.assertIn('pending-one', json.dumps(source))
        self.assertNotIn('private-argument', json.dumps(source))

    def test_publication_preserves_original_roles_pins_and_projection(self):
        self.rt.TRANSCRIPT_MODE = 'metadata'
        before = deepcopy(self.rows[0]); frozen = self.freeze()
        result = self.publish(self.options(frozen))
        self.assertTrue(result['success'], result)
        for key in before:self.assertEqual(before[key], self.rows[0][key])
        self.assertEqual(result['request_projection'], 'unchanged')
        self.assertEqual(self.rows[0]['preferred_view'], 'summary')
        self.assertNotEqual(result['before_revision'], result['after_revision'])
        record = cards._read(self.root/'aurora_message_cards', result['record_id'])
        self.assertEqual(record['stage'], 'intent')
        self.assertEqual(record['metadata']['author']['name'], 'model:fixture-model')
        historical = transcript.recorded_message_metadata(self.rows[0])
        self.assertEqual(historical['summary'], self.rows[0]['summary'])
        self.assertEqual(historical['card_publication']['record_id'], result['record_id'])

    def test_files_are_claimed_links_not_visited(self):
        metadata=dict(files=[dict(label='Never open', roles=['changed'], evidence='claimed',
            reference=dict(uri='https://invalid.example/private', revision=None, availability='unknown'))])
        result=self.publish(self.options(self.freeze(), metadata))
        self.assertTrue(result['success']);self.assertEqual(self.rows[0]['files'],metadata['files'])

    def test_patch_preserves_other_fields_and_revision_lineage(self):
        first=self.publish(self.options(self.freeze()))
        second=self.publish(self.options(self.freeze(), dict(preferred_view='original'), 'pub-two'))
        self.assertTrue(second['success']);self.assertEqual(self.rows[0]['description'],'Short outcome')
        saved=cards._read(self.root/'aurora_message_cards',second['record_id'])
        self.assertEqual(saved['predecessor']['record_id'],first['record_id'])

    def test_stale_message_and_metadata_reject_without_overwriting(self):
        for field,value in [('content',{'type':'text','text':'Changed'}),('summary','Newer summary')]:
            with self.subTest(field=field):
                options=self.options(self.freeze(), identity='pub-'+field)
                self.rows[0][field]=value;before=deepcopy(self.rows)
                result=self.publish(options)
                self.assertFalse(result['success']);self.assertEqual(self.rows,before)

    def test_later_ledger_change_invalidates_frozen_evidence(self):
        self.origin()
        with self.controller.response_command_scope(self.delivery):pass
        frozen=self.freeze('response_commands')
        self.controller.record_command_admission(self.entry('late'))
        result=self.publish(self.options(frozen))
        self.assertFalse(result['success']);self.assertNotIn('description',self.rows[0])

    def test_exact_duplicates_and_changed_payload_conflicts(self):
        options=self.options(self.freeze());first=self.publish(options);before=deepcopy(self.rows)
        second=self.publish(options)
        self.assertTrue(second['success']);self.assertTrue(second['duplicate_suppressed'])
        self.assertFalse(second['current_state_revalidated']);self.assertEqual(self.rows,before)
        conflict=self.publish(dict(options,metadata={'description':'Different'}))
        self.assertEqual(conflict['reason'],'request_conflict');self.assertEqual(self.rows,before)
        self.assertEqual(first['record_id'],second['record_id'])

    def test_duplicate_after_restart_is_historical_and_does_not_restore_chat(self):
        options=self.options(self.freeze());first=self.publish(options)
        self.journal=MutationAdmissionJournal(self.root,session_id='restarted')
        self.rows.clear()
        result=self.publish(options)
        self.assertTrue(result['duplicate_suppressed']);self.assertEqual(self.rows,[])
        self.assertEqual(result['record_id'],first['record_id'])
        code="""import json,sys
from aurora_control_plane import MutationAdmissionJournal
j=MutationAdmissionJournal(sys.argv[1],session_id='fresh-process')
o=json.loads(sys.argv[2])
from aurora_summary_cards import _json
r=j.reserve(_json(o,393216).decode(),client_id='aurora-message-card',request_id=o['publication_id'])
print(json.dumps({'decision':r['decision'],'id':r['terminal_receipt']['card_result']['record_id']}))
"""
        run=subprocess.run([sys.executable,'-X','utf8','-c',code,str(self.root),json.dumps(options)],capture_output=True,text=True,timeout=20)
        self.assertEqual(run.returncode,0,run.stderr)
        saved=json.loads(run.stdout);self.assertEqual(saved['decision'],'duplicate_terminal')
        self.assertEqual(saved['id'],first['record_id'])

    def test_restart_rejects_command_evidence_without_restoring_task(self):
        self.origin()
        with self.controller.response_command_scope(self.delivery):pass
        options=self.options(self.freeze('response_commands'))
        self.rt.TASK_CONTINUATION=TaskContinuation()
        self.assertFalse(self.publish(options)['success'])

    def test_failure_before_history_apply_preserves_original_and_consumes_id(self):
        options=self.options(self.freeze())
        self.rt.publish_chat_history=lambda *a,**k:(_ for _ in ()).throw(OSError('fixture storage failure'))
        result=self.publish(options)
        self.assertFalse(result['success']);self.assertEqual(self.rows,self.original)
        self.assertTrue(self.publish(options)['duplicate_suppressed'])

    def test_failure_after_apply_is_uncertain_and_never_replays(self):
        options=self.options(self.freeze())
        def fail(proposed,*a,**k):
            self.rows[:]=proposed
            raise OSError('fixture after-apply failure')
        self.rt.publish_chat_history=fail
        result=self.publish(options);before=deepcopy(self.rows)
        self.assertEqual(result['effect_status'],'uncertain')
        self.assertTrue(Path(result['artifact']).is_file());self.assertEqual(result['edited_count'],1)
        self.assertTrue(self.publish(options)['duplicate_suppressed']);self.assertEqual(before,self.rows)

    def test_missing_terminal_ack_stays_uncertain_across_restart(self):
        options=self.options(self.freeze())
        with patch.object(self.journal,'record_terminal',side_effect=OSError('fixture ack failure')):
            result=self.publish(options)
        self.assertEqual(result['effect_status'],'uncertain')
        self.journal=MutationAdmissionJournal(self.root,session_id='restart')
        result=self.publish(options)
        self.assertEqual(result['reason'],'duplicate_uncertain');self.assertFalse(result['replay_attempted'])

    def test_cancel_before_mutation_records_nonapplication(self):
        options=self.options(self.freeze())
        result=cards.publish(self.rt,options,False,lambda:(_ for _ in ()).throw(WorkCancelled('fixture')))
        self.assertFalse(result['success']);self.assertTrue(result['cancelled']);self.assertEqual(self.rows,self.original)

    def test_corrupt_frozen_record_is_preserved_and_rejected(self):
        frozen=self.freeze();path=Path(frozen['artifact']);path.write_text('{}')
        result=self.publish(self.options(frozen))
        self.assertFalse(result['success']);self.assertEqual(path.read_text(),'{}')
        self.assertEqual(self.rows,self.original)

    def test_sensitive_original_is_disclosed_as_redacted_and_metadata_rejects_it(self):
        secret='sk-'+('x'*30)
        self.rows[0]['content']['text']=secret
        frozen=self.freeze();self.assertTrue(frozen['source_redacted'])
        self.assertNotIn(secret,Path(frozen['artifact']).read_text())
        result=self.publish(self.options(frozen,dict(description=secret)))
        self.assertFalse(result['success']);self.assertNotIn('description',self.rows[0])

    def test_bad_types_unknown_fields_forged_authorship_and_bounds(self):
        frozen=self.freeze()
        for value in ({'role':'system'},{'description':False},{'author':{'kind':'human'}},
                      {'preferred_view':'magic'},{'summary':'x'*16001},{'files':[{}]},{}):
            with self.subTest(value=str(value)[:80]),self.assertRaises(ValueError):
                cards.parse_arguments('PUBLISH_MESSAGE_CARD',[frozen['freeze_id'],'p',encode(value)])
        duplicate=base64.urlsafe_b64encode(b'{"summary":"a","summary":"b"}').decode()
        with self.assertRaises(ValueError):cards.parse_arguments('PUBLISH_MESSAGE_CARD',[frozen['freeze_id'],'p',duplicate])
        with self.assertRaises(ValueError):cards.parse_arguments('PUBLISH_MESSAGE_CARD',[frozen['freeze_id'],'../p',encode({'summary':'a'})])

    def test_frozen_artifact_failure_leaves_no_metadata_or_staging_files(self):
        with patch.object(cards,'publish_file',side_effect=OSError('fixture full disk')):
            with self.assertRaises(OSError):self.freeze()
        self.assertEqual(self.rows,self.original)
        self.assertEqual(list((self.root/'aurora_message_cards').glob('*.pending')),[])

    def test_real_contracts_and_runtime_wrappers(self):
        from aurora_command_contracts import validate_command_arguments, command_failure_stops_batch, describe_command_contract
        tree=ast.parse(Path('aurora2.py').read_text(encoding='utf-8-sig'))
        for name in cards.COMMANDS:
            self.assertTrue(command_failure_stops_batch(name))
            self.assertEqual(describe_command_contract(name)['parameter_validation'],'pre_dispatch')
        revision=inspect_or_read(self.rows,['message-one'])['revision']
        validate_command_arguments('FREEZE_MESSAGE_CARD',['message-one',revision,'message'])
        functions=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in ('freeze_message_card_command','publish_message_card_command')]
        scope={'sys':NS(modules={'guarded':self.rt}),'__name__':'guarded'}
        exec(compile(ast.Module(body=functions,type_ignores=[]),'<guarded-card-wrappers>','exec'),scope)
        frozen=scope['freeze_message_card_command'](['message-one',revision,'message'],False)
        self.assertTrue(frozen['success'],frozen)
        result=scope['publish_message_card_command']([frozen['readback']['freeze_id'],'wire-one',encode({'description':'Via command'})],False)
        self.assertTrue(result['success'],result);self.assertEqual(self.rows[0]['description'],'Via command')

    def test_exclusive_publication_race_applies_once(self):
        options=self.options(self.freeze());results=[]
        threads=[threading.Thread(target=lambda:results.append(self.publish(options))) for _ in range(2)]
        for thread in threads:thread.start()
        for thread in threads:thread.join(5);self.assertFalse(thread.is_alive())
        self.assertEqual(len(results),2);self.assertEqual(sum(bool(r.get('duplicate_suppressed')) for r in results),1)
        self.assertEqual(len(list((self.root/'aurora_message_cards').glob('publication-*.json'))),1)

    def test_existing_prompt_projection_is_byte_identical_after_publication(self):
        from aurora_history_controls import prompt_history_entry
        tree=ast.parse(Path('aurora2.py').read_text(encoding='utf-8-sig'))
        node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='build_recent_history_messages')
        scope={'prompt_history_entry':prompt_history_entry}
        exec(compile(ast.Module(body=[node],type_ignores=[]),'<guarded-history-format>','exec'),scope)
        before=scope['build_recent_history_messages'](self.rows)
        self.assertTrue(self.publish(self.options(self.freeze()))['success'])
        self.assertEqual(scope['build_recent_history_messages'](self.rows),before)
        shown=inspect_or_read(self.rows,['message-one'])
        read=inspect_or_read(self.rows,['message-one',shown['revision'],'summary'])
        self.assertEqual(read['value'],self.rows[0]['summary'])
        self.assertEqual(shown['card_publication'],self.rows[0]['card_publication'])

    def test_actual_batch_parser_dispatch_and_external_mutation_classification(self):
        from tests.test_aurora_command_ingress import RuntimeIngressTests
        fixture=RuntimeIngressTests();fixture.setUp()
        try:
            for name in cards.COMMANDS:
                fixture.scope['command_dispatch'][name]=lambda args,user,n=name:cards.execute(self.rt,n,args,user)
            frozen=self.freeze()
            command=cards.encode_publication_command(frozen['freeze_id'],'batch-publication',{'description':'Quotes "comma, paren()" and Unicode 🙂'})
            self.assertTrue(fixture.scope['is_external_mutation_command'](command))
            rejected=fixture.scope['handle_commands'](command+'; SHOW_RUNTIME()')
            self.assertFalse(rejected['success']);self.assertNotIn('description',self.rows[0])
            result=fixture.scope['handle_commands'](command)
            self.assertTrue(result['success'],result)
            self.assertEqual(len(result['history_command_results']),1)
            self.assertIn('Unicode 🙂',self.rows[0]['description'])
        finally:fixture.doCleanups()

    def test_unrelated_response_does_not_invalidate_frozen_command_evidence(self):
        self.origin()
        with self.controller.response_command_scope(self.delivery):pass
        frozen=self.freeze('response_commands')
        other=NS(task_id=self.task_id,inference_request_id='turn-'+'c'*32,model='fixture-model')
        self.controller.record_request_progress(other,'responded')
        with self.controller.response_command_scope(other):pass
        self.assertTrue(self.publish(self.options(frozen))['success'])

    def test_cancellation_during_file_publication_cleans_owned_staging(self):
        root=cards._root(self.rt);calls=[]
        def cancel():
            calls.append(1)
            if len(calls)==3:raise WorkCancelled('fixture staging cancellation')
        with self.assertRaises(WorkCancelled):
            cards._write(root,dict(schema=cards.SCHEMA,kind='freeze',evidence={}),cancel)
        self.assertEqual(list(root.glob('*.pending')),[])
        self.assertEqual(list(root.glob('freeze-*.json')),[])

    def test_publication_evidence_and_transcripts_are_excluded_from_public_export(self):
        from tools.build_public_snapshot import selected
        self.assertTrue(selected('aurora_message_card_publication.py'))
        self.assertFalse(selected('aurora_message_cards/freeze-'+'a'*64+'.json'))
        self.assertFalse(selected('aurora_message_cards/publication-'+'b'*64+'.json'))


if __name__=='__main__':unittest.main()
