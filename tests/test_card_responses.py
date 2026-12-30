"""Matched full/incremental card context and retained-chain ownership; offline only."""
from copy import deepcopy
import json
import unittest

import aurora_card_projection as projection
from aurora_message_card_reads import inspect_or_read
from aurora_context_accounting import inspect_payload
from aurora_responses_reasoning import ResponsesReasoningSession, ResponsesReasoningError, ASTRA_MODEL
from test_aurora_responses_reasoning import completed
from test_card_projection import message

POLICY='fresh_chain_on_change'


class CardResponsesTests(unittest.TestCase):
    def setUp(self):
        self.rows=[message()]
        self.session=ResponsesReasoningSession()
        self.labels={0:dict(component='base_system'),1:dict(component='history',message_id='one'),2:dict(component='current_input')}

    def config(self,view='summary',policy=POLICY):
        options=dict(mode='off' if view=='off' else 'selected',responses_policy=policy)
        if view!='off':options['items']=[dict(message_id='one',revision=inspect_or_read(self.rows,['one'])['revision'],view=view)]
        return json.dumps(options)

    def assemble(self,view='summary',**kwargs):
        messages=[dict(role='system',content='Keep exact constraint.'),
                  dict(role='assistant',content=self.rows[0]['content']['text']),dict(role='user',content='CURRENT')]
        return projection.project_request(messages,self.labels,self.rows,self.config(view,**kwargs),full_context=False)

    def prepare(self,view='summary',*,navigation_identity='',navigation_policy='reject',effort='low',**kwargs):
        messages,labels,audit=self.assemble(view,**kwargs)
        request=self.session.prepare(dict(model=ASTRA_MODEL,messages=messages,reasoning_effort=effort),base_effort='low',
            current_messages=projection.incremental_messages(messages,labels,{'navigation_card'}),
            card_identity=audit['responses_identity'],card_policy=audit['responses_policy'],
            navigation_identity=navigation_identity,navigation_policy=navigation_policy)
        return request,audit

    def test_full_history_baseline_then_selected_unchanged_replace_remove_restore(self):
        first,_=self.prepare('off');self.session.complete(first,completed(1))
        self.assertIn('Original detailed evidence.',str(first.payload))
        second,_=self.prepare();self.assertNotIn('previous_response_id',second.payload)
        self.assertNotIn('Original detailed evidence.',str(second.payload));self.assertIn('Detailed result',str(second.payload))
        self.session.complete(second,completed(2))
        third,_=self.prepare();self.assertEqual(third.payload['previous_response_id'],'resp_2')
        self.assertNotIn('Detailed result',str(third.payload));self.assertNotIn('Original detailed evidence.',str(third.payload))
        self.assertTrue(inspect_payload(third.payload)['inherited_context_unknown'])
        self.session.complete(third,completed(3))
        fourth,_=self.prepare('description');self.assertNotIn('previous_response_id',fourth.payload)
        self.assertIn('Brief result',str(fourth.payload));self.assertNotIn('Detailed result',str(fourth.payload))
        self.session.complete(fourth,completed(4))
        fifth,_=self.prepare('off');self.assertNotIn('previous_response_id',fifth.payload)
        self.assertIn('Original detailed evidence.',str(fifth.payload));self.assertNotIn('READ_MESSAGE_CARD(',str(fifth.payload))
        self.assertEqual(self.session.snapshot()['last_request']['context_transition']['card_action'],'remove')
        self.session.complete(fifth,completed(5))
        self.assertEqual(self.session.snapshot()['card_reseeds'],3)
        self.assertEqual(self.session.snapshot()['navigation_reseeds'],0)
        sixth,_=self.prepare('off',policy='reject');self.assertEqual(sixth.payload['previous_response_id'],'resp_5')

    def test_off_and_default_reject_unchanged(self):
        self.assertEqual(projection.normalize_projection('{"mode":"off"}'),projection.LEGACY_CONFIG)
        with self.assertRaisesRegex(ValueError,'full-history'):self.assemble(policy='reject')
        first,_=self.prepare();self.session.complete(first,completed())
        before=self.session.snapshot()
        with self.assertRaises(ResponsesReasoningError):self.prepare('off',policy='reject')
        self.assertEqual(self.session.snapshot(),before)

    def test_policy_values_are_explicit_and_off_keeps_no_selection(self):
        for value in ('automatic',None,True,{}):
            with self.subTest(value=value),self.assertRaises(ValueError):
                projection.normalize_projection(json.dumps(dict(mode='off',responses_policy=value)))
        with self.assertRaises(ValueError):projection.normalize_projection('{"mode":"off","items":[],"responses_policy":"fresh_chain_on_change"}')

    def test_reordered_settings_and_completion_policy_do_not_duplicate_same_text(self):
        _,_,audit=self.assemble()
        out,labels,_=self.assemble('off')
        options=json.loads(self.config());options['completion_evidence']='current_or_frozen'
        changed=projection.project_request(out,labels,self.rows,json.dumps(options),full_context=False)
        self.assertEqual(changed[2]['responses_identity'],audit['responses_identity'])
        self.assertNotEqual(changed[2]['configuration_sha256'],audit['configuration_sha256'])

    def test_preference_change_requires_new_revision_and_reseeds(self):
        first,a=self.prepare();self.session.complete(first,completed())
        stale=self.config();self.rows[0]['preferred_view']='description'
        msgs,labels,_=self.assemble('off')
        with self.assertRaisesRegex(ValueError,'changed'):projection.project_request(msgs,labels,self.rows,stale,full_context=False)
        next_request,b=self.prepare();self.assertNotEqual(a['responses_identity'],b['responses_identity'])
        self.assertNotIn('previous_response_id',next_request.payload)
        self.assertIn('Detailed result',str(next_request.payload))

    def test_prefix_history_never_leaks_unprojected_original_on_continuation(self):
        self.labels[1]['component']='history_prefix'
        first,_=self.prepare();self.session.complete(first,completed())
        second,_=self.prepare();self.assertNotIn('Original detailed evidence.',str(second.payload))
        self.assertNotIn('READ_MESSAGE_CARD(',str(second.payload))
        self.assertIn('Keep exact constraint.',str(second.payload));self.assertIn('CURRENT',str(second.payload))

    def test_evicted_projection_is_removed_without_forcing_history(self):
        first,_=self.prepare();self.session.complete(first,completed())
        self.labels[1]['message_id']='different'
        second,audit=self.prepare()
        self.assertEqual(audit['responses_identity'],'');self.assertEqual(audit['rows'][0]['status'],'not_selected_by_history')
        self.assertNotIn('previous_response_id',second.payload)

    def test_two_selectors_are_independent(self):
        first,_=self.prepare(navigation_identity='a'*64,navigation_policy=POLICY);self.session.complete(first,completed(1))
        second,_=self.prepare(navigation_identity='a'*64,navigation_policy=POLICY);self.session.complete(second,completed(2))
        third,_=self.prepare('description',navigation_identity='a'*64,navigation_policy=POLICY)
        self.assertNotIn('previous_response_id',third.payload);self.session.complete(third,completed(3))
        fourth,_=self.prepare('description',navigation_identity='b'*64,navigation_policy=POLICY)
        self.assertNotIn('previous_response_id',fourth.payload);self.session.complete(fourth,completed(4))
        before=self.session.snapshot()
        with self.assertRaises(ResponsesReasoningError):self.prepare('off',navigation_identity='b'*64,navigation_policy='reject')
        self.assertEqual(self.session.snapshot(),before)

    def test_failure_or_cancel_never_commits_or_silently_unblocks(self):
        for failure in ('fail','invalidate'):
            with self.subTest(failure=failure):
                self.session=ResponsesReasoningSession();first,_=self.prepare();self.session.complete(first,completed())
                old=self.session.snapshot()['card_identity'];next_request,_=self.prepare('description')
                if failure=='fail':self.session.fail(next_request,'unknown result')
                else:self.session.invalidate('cancelled during request')
                self.assertEqual(self.session.snapshot()['card_identity'],old)
                with self.assertRaises(ResponsesReasoningError):self.session.complete(next_request,completed(2))
                for view in ('off','summary','description'):
                    with self.assertRaises(ResponsesReasoningError):self.prepare(view)
                self.session.reset('operator');request,_=self.prepare('off')
                self.assertNotIn('previous_response_id',request.payload)

    def test_pending_owner_cannot_be_replaced(self):
        first,_=self.prepare();before=self.session.snapshot()
        with self.assertRaises(ResponsesReasoningError):self.prepare('off')
        with self.assertRaises(ResponsesReasoningError):self.session.reset('operator')
        self.assertEqual(self.session.snapshot(),before)

    def test_context_budget_and_invalid_input_do_not_mutate_session(self):
        first,_=self.prepare();self.session.complete(first,completed())
        self.session.max_request_bytes=10
        before=self.session.snapshot()
        with self.assertRaises(ValueError):self.prepare('off')
        self.assertEqual(self.session.snapshot(),before)
        for identity in ('wrong',{},True):
            with self.assertRaises(ValueError):self.session.context_transition(card_identity=identity,card_policy=POLICY)
        self.assertEqual(self.session.snapshot(),before)

    def test_one_turn_effort_restores_across_replacement(self):
        first,_=self.prepare();self.session.complete(first,completed())
        high,_=self.prepare('description',effort='high');self.assertEqual(high.payload['reasoning'],dict(effort='low'))
        self.assertEqual(high.payload['input'][-2]['reasoning'],dict(effort='high'));self.session.complete(high,completed(2))
        low,_=self.prepare('description');self.assertEqual(low.payload['input'][-2]['reasoning'],dict(effort='low'))

    def test_no_incremental_fallback_or_remote_deletion_claim(self):
        first,audit=self.prepare();self.session.complete(first,completed())
        with self.assertRaises(ValueError):self.session.prepare(dict(model=ASTRA_MODEL,messages=[]),base_effort='low',card_identity=audit['responses_identity'],card_policy=POLICY)
        request,_=self.prepare('off')
        self.assertFalse(self.session.snapshot()['last_request']['context_transition']['remote_history_deleted'])


if __name__=='__main__':unittest.main()
