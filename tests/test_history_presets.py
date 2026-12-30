"""Matched history presets against exact originals; no live providers or inputs."""
from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import aurora_card_projection as projection
from aurora_context_accounting import inspect_payload,source_manifest
from aurora_runtime_work import WorkCancelled
from aurora_settings_registry import coerce_setting_value


def assistant(identity):
    return dict(message_id=identity,role='assistant',content={'type':'text','text':('Exact work '+identity+'\n')*500},
        description='Brief description '+identity,summary='Summary and unresolved constraint '+identity,
        preferred_view='summary',response_origin={'fixture':True})


def closed(_):return dict(routing_state='closed',coverage='complete',counts={},proposals={})


class HistoryPresetTests(unittest.TestCase):
    def setUp(self):
        self.rows=[assistant('old'),dict(message_id='u1',role='user',content='Keep my precise requirement.')]
        self.rows += [assistant('recent'+str(n)) for n in range(6)]
        self.rows += [dict(message_id='u2',role='user',content='Current request verbatim.')]

    def assemble(self,config=None,**kwargs):
        msgs=[dict(role='system',content='Exact Init')]+[dict(role=r['role'],content=r['content']['text'] if isinstance(r['content'],dict) else r['content']) for r in self.rows]
        labels={0:dict(component='base_system')};labels.update({i+1:dict(component='history',message_id=r.get('message_id')) for i,r in enumerate(self.rows)})
        labels[len(self.rows)]['component']='current_input'
        return projection.project_request(msgs,labels,self.rows,json.dumps(config) if config else projection.DEFAULT_CONFIG,
            completion=kwargs.pop('completion',closed),**kwargs),msgs

    def test_default_hybrid_retains_recent_and_user_system_verbatim(self):
        before=deepcopy(self.rows);(out,labels,audit),original=self.assemble()
        self.assertEqual(self.rows,before);self.assertNotEqual(out[1],original[1]);self.assertEqual(out[2:],original[2:])
        self.assertEqual(out[0],original[0]);self.assertEqual(audit['projected_occurrences'],1)
        self.assertIn('Summary and unresolved',out[1]['content']);self.assertNotIn('Brief description',out[1]['content'])
        self.assertIn('READ_MESSAGE_CARD(old,',out[1]['content']);self.assertEqual(audit['mode'],'hybrid')
        self.assertEqual(coerce_setting_value('context.card_projection',projection.DEFAULT_CONFIG),projection.normalize_projection(projection.DEFAULT_CONFIG))

    def test_runtime_environment_default_is_hybrid_but_existing_value_wins(self):
        source=Path('aurora2.py').read_text(encoding='utf-8-sig')
        self.assertIn("os.getenv('AURORA_CARD_PROJECTION',card_projection.DEFAULT_CONFIG)",source)
        self.assertEqual(json.loads(projection.normalize_projection(projection.LEGACY_CONFIG)),{'mode':'off'})

    def test_latest_two_user_spans_survive_even_with_zero_recent_count(self):
        (out,_,audit),old=self.assemble(dict(mode='hybrid',keep_recent=0))
        self.assertEqual(out[2:],old[2:]);self.assertEqual(audit['projected_occurrences'],1)

    def test_fewer_user_boundaries_keeps_all_originals(self):
        self.rows.pop(1);(out,_,audit),old=self.assemble()
        self.assertEqual(out,old);self.assertEqual(audit['projected_occurrences'],0)

    def test_summary_description_and_preferred_are_distinct(self):
        for mode,expected in [('summary','Summary and unresolved'),('description','Brief description'),('preferred','Brief description')]:
            with self.subTest(mode=mode):
                self.rows[0]['preferred_view']='description'
                (out,_,audit),old=self.assemble(dict(mode=mode,keep_recent=6,keep_user_turns=2))
                self.assertIn(expected,out[1]['content']);self.assertEqual(out[2:],old[2:])

    def test_original_with_references_is_full_retained_text_not_transcript_claim(self):
        (out,_,audit),old=self.assemble(dict(mode='original_references',keep_recent=6,keep_user_turns=2))
        self.assertIn(old[1]['content'],out[1]['content']);self.assertIn('READ_MESSAGE_CARD(old,',out[1]['content'])
        self.assertIn('not full-turn',audit['scope'])

    def test_explicit_keep_original_and_saved_original_preference_win(self):
        (out,_,audit),old=self.assemble(dict(mode='hybrid',keep_original=['old']))
        self.assertEqual(out,old);self.assertEqual(audit['preset']['retained_reasons']['keep_original'],1)
        self.rows[0]['preferred_view']='original';(out,_,_),old=self.assemble();self.assertEqual(out,old)

    def test_pin_important_and_explicit_protection_stay_original(self):
        for change,policy in [({'pinned':True},'legacy'),({'important':True},'legacy'),({'Exemption':'Init'},'legacy'),({'context_policy':{'protect_compaction':True}},'explicit')]:
            with self.subTest(change=change):
                previous=deepcopy(self.rows[0]);self.rows[0].update(change)
                (out,_,_),old=self.assemble(policy_mode=policy);self.assertEqual(out,old);self.rows[0]=previous

    def test_untracked_or_unknown_work_is_not_automatically_compacted(self):
        del self.rows[0]['response_origin'];(out,_,audit),old=self.assemble();self.assertEqual(out,old)
        self.rows[0]['response_origin']={};(out,_,_),old=self.assemble(completion=lambda _:dict(status='not_recorded'))
        self.assertEqual(out,old)

    def test_every_unfinished_or_failed_command_class_keeps_original(self):
        for key in ('pending','missing','unknown','failed','blocked','cancelled'):
            with self.subTest(key=key):
                (out,_,_),old=self.assemble(completion=lambda _:dict(closed(None),counts={key:1}));self.assertEqual(out,old)
        for key in ('held_count','rejected_count','suppressed_count'):
            with self.subTest(key=key):
                (out,_,_),old=self.assemble(completion=lambda _:dict(closed(None),proposals={key:1}));self.assertEqual(out,old)

    def test_missing_empty_invalid_and_nonreducing_summaries_keep_original(self):
        for value in (None,'',{'bad':'type'},'x'*16000):
            with self.subTest(value=type(value)):
                if value is None:self.rows[0].pop('summary',None)
                else:self.rows[0]['summary']=value
                (out,_,_),old=self.assemble();self.assertEqual(out,old)

    def test_budget_and_stale_emitted_text_keep_original_with_notice(self):
        with patch.object(projection,'MAX_PROJECTED_BYTES',10):
            (out,_,audit),old=self.assemble();self.assertEqual(out,old);self.assertIn('projection_budget',audit['preset']['retained_reasons'])
        (unused,labels,_),msgs=self.assemble();msgs[1]['content']='Modified emitted text'
        out,_,audit=projection.project_request(msgs,labels,self.rows,projection.DEFAULT_CONFIG,completion=closed)
        self.assertEqual(out,msgs);self.assertIn('emitted_source_changed',audit['preset']['retained_reasons'])

    def test_demand_reads_are_references_not_loaded_file_bodies(self):
        self.rows[0]['files']=[{'path':'never-open-secret.txt','role':'read'}]
        (out,_,audit),_=self.assemble();self.assertNotIn('never-open-secret',out[1]['content'])
        self.assertNotIn('Summary and unresolved',json.dumps(audit));self.assertIn('files,0,8',out[1]['content'])

    def test_projection_accounting_uses_actual_text_and_reference_overhead(self):
        (out,labels,audit),original=self.assemble()
        report=inspect_payload({'messages':out},source_manifest(out,labels));baseline=inspect_payload({'messages':original})
        self.assertLess(report['text_estimate'],baseline['text_estimate']);self.assertEqual(report['rows'][1]['card_projection_view'],'summary')
        self.assertIn('Originals retained by preset',projection.format_projection(audit))

    def test_cancellation_propagates_without_source_mutation(self):
        before=deepcopy(self.rows)
        def cancel():raise WorkCancelled('fixture')
        with self.assertRaises(WorkCancelled):self.assemble(check=cancel)
        self.assertEqual(self.rows,before)

    def test_invalid_options_reject_without_coercion(self):
        for change in [dict(keep_recent=True),dict(keep_recent=-1),dict(keep_user_turns=0),dict(keep_original=['old','old']),dict(keep_original=['path/file']),dict(items=[]),dict(extra=True),dict(completion_evidence='guess'),dict(responses_policy='guess')]:
            with self.subTest(change=change),self.assertRaises(ValueError):projection.normalize_projection(json.dumps(dict(mode='hybrid',**change)))

    def test_scan_and_candidate_limits_disclose_kept_history(self):
        self.rows=[assistant('a'+str(i)) for i in range(300)]+self.rows[1:]
        (_,_,audit),_=self.assemble();self.assertEqual(audit['preset']['scanned_rows'],256)
        self.assertGreater(audit['preset']['older_rows_not_scanned'],0);self.assertEqual(audit['preset']['candidates'],32)
        self.assertGreater(audit['preset']['retained_reasons']['candidate_limit'],0)

    def test_retained_responses_replace_remove_and_do_not_resend_originals(self):
        from aurora_responses_reasoning import ResponsesReasoningSession,ASTRA_MODEL
        from test_aurora_responses_reasoning import completed
        session=ResponsesReasoningSession()
        def send(config=None):
            (out,labels,audit),_=self.assemble(config,full_context=False)
            return session.prepare(dict(model=ASTRA_MODEL,messages=out,reasoning_effort='low'),base_effort='low',
                current_messages=projection.incremental_messages(out,labels,()),card_identity=audit['responses_identity'],card_policy=audit['responses_policy'])
        first=send();self.assertIn('Summary and unresolved',str(first.payload));session.complete(first,completed(1))
        second=send();self.assertEqual(second.payload['previous_response_id'],'resp_1');self.assertNotIn('Summary and unresolved',str(second.payload));session.complete(second,completed(2))
        self.rows[0]['preferred_view']='original';third=send();self.assertNotIn('previous_response_id',third.payload)
        self.assertIn('Exact work old',str(third.payload))

    def test_frozen_acknowledged_evidence_supports_hybrid_after_restart(self):
        from tests.test_card_evidence import CardEvidenceTests
        f=CardEvidenceTests();f.setUp();self.addCleanup(f.doCleanups)
        f.f.rows[0]['content']['text']='Frozen exact work. '*500;f.f.rows[0].pop('response_origin');f.f.origin()
        self.assertTrue(f.publish_response()['success']);f.restarted();self.rows[0]=deepcopy(f.f.rows[0])
        before=f.fingerprint_files()
        (out,_,audit),_=self.assemble(completion=lambda row:projection.response_completion(f.f.rt,row),frozen_completion=projection.FrozenCompletionReader(f.f.rt).read)
        self.assertEqual(audit['projected_occurrences'],1);self.assertIn('Result; unresolved',out[1]['content'])
        self.assertEqual(f.fingerprint_files(),before)

    def test_duplicate_ids_and_malformed_identity_keep_originals(self):
        self.rows.insert(1,deepcopy(self.rows[0]));(out,_,_),old=self.assemble();self.assertEqual(out,old)
        self.rows[0]['message_id']=None;(out,_,audit),old=self.assemble();self.assertEqual(out[1],old[1])
        self.assertIn('invalid_identity',audit['preset']['retained_reasons'])

    def test_missing_frozen_evidence_retains_original_instead_of_guessing(self):
        def unavailable(_):raise ValueError('not verified')
        (out,_,audit),old=self.assemble(completion=lambda _:dict(status='not_recorded_in_current_task'),frozen_completion=unavailable)
        self.assertEqual(out,old);self.assertIn('protected_missing_stale_or_unverified',audit['preset']['retained_reasons'])


if __name__=='__main__':unittest.main()
