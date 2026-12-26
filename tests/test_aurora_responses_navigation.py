"""Optional navigation transitions preserve provider-chain ownership and legacy defaults."""
import copy
import unittest

from aurora_responses_reasoning import ResponsesReasoningSession, ResponsesReasoningError
from test_aurora_responses_reasoning import payload, completed
from aurora_context_accounting import inspect_payload

POLICY='fresh_chain_on_change'
A='a'*64
B='b'*64


class NavigationSessionTests(unittest.TestCase):
    def prepare(self,session,identity=A,policy=POLICY,effort='low'):
        body=payload(effort,message='CURRENT')
        if identity:body['messages'].insert(1,dict(role='user',content='CARD_'+identity))
        return session.prepare(body,base_effort='low',current_messages=[dict(role='user',content='CURRENT')],
            navigation_identity=identity,navigation_policy=policy)

    def test_initial_continue_replace_remove_and_return_to_legacy(self):
        session=ResponsesReasoningSession()
        first=self.prepare(session);session.complete(first,completed(1))
        self.assertNotIn('previous_response_id',first.payload)
        self.assertIn('CARD_'+A,str(first.payload))
        second=self.prepare(session)
        self.assertEqual(second.payload['previous_response_id'],'resp_1')
        self.assertNotIn('CARD_',str(second.payload))
        self.assertTrue(inspect_payload(second.payload)['inherited_context_unknown'])
        session.complete(second,completed(2))
        third=self.prepare(session,B)
        self.assertNotIn('previous_response_id',third.payload)
        self.assertIn('CARD_'+B,str(third.payload));self.assertNotIn('CARD_'+A,str(third.payload))
        self.assertFalse(inspect_payload(third.payload)['inherited_context_unknown'])
        self.assertEqual(session.snapshot()['navigation_identity'],A)  # Not committed before success.
        self.assertEqual(session.snapshot()['last_request']['context_transition']['action'],'replace')
        session.complete(third,completed(3))
        fourth=self.prepare(session,'')
        self.assertNotIn('previous_response_id',fourth.payload);self.assertNotIn('CARD_',str(fourth.payload))
        self.assertEqual(session.snapshot()['last_request']['context_transition']['action'],'remove')
        session.complete(fourth,completed(4))
        fifth=self.prepare(session,'','reject')
        self.assertEqual(fifth.payload['previous_response_id'],'resp_4')
        session.complete(fifth,completed(5))
        self.assertEqual(session.snapshot()['navigation_identity'],'')
        self.assertEqual(session.snapshot()['navigation_reseeds'],2)

    def test_default_gate_and_off_do_not_silently_drop_retained_cards(self):
        session=ResponsesReasoningSession()
        with self.assertRaises(ResponsesReasoningError):self.prepare(session,policy='reject')
        request=self.prepare(session);session.complete(request,completed())
        before=session.snapshot()
        with self.assertRaises(ResponsesReasoningError):self.prepare(session,'','reject')
        self.assertEqual(session.snapshot(),before)
        session.reset('operator');request=self.prepare(session,'','reject')
        self.assertNotIn('previous_response_id',request.payload)

    def test_failed_replacement_does_not_commit_or_reset_uncertainty(self):
        session=ResponsesReasoningSession();first=self.prepare(session);session.complete(first,completed(1))
        second=self.prepare(session,B);session.fail(second,'network result uncertain')
        before=copy.deepcopy(session.snapshot())
        self.assertEqual(before['navigation_identity'],A)
        self.assertEqual(before['previous_response_id'],'resp_1')
        self.assertTrue(before['completion_uncertain'])
        for identity in (A,B,''):
            with self.subTest(identity=identity),self.assertRaises(ResponsesReasoningError):self.prepare(session,identity)
        self.assertEqual(session.snapshot(),before)
        with self.assertRaises(ResponsesReasoningError):session.complete(second,completed(2))
        session.reset('operator');request=self.prepare(session,B)
        self.assertNotIn('previous_response_id',request.payload)

    def test_invalidation_cannot_be_bypassed_by_replacement_or_late_completion(self):
        session=ResponsesReasoningSession();first=self.prepare(session);session.complete(first,completed())
        request=self.prepare(session,B);session.invalidate('history edited')
        with self.assertRaises(ResponsesReasoningError):session.complete(request,completed(2))
        with self.assertRaises(ResponsesReasoningError):self.prepare(session,'')
        self.assertEqual(session.snapshot()['navigation_identity'],A)

    def test_replacement_reapplies_effort_and_returns_to_low(self):
        session=ResponsesReasoningSession();first=self.prepare(session);session.complete(first,completed(1))
        request=self.prepare(session,B,effort='high')
        self.assertEqual(request.payload['reasoning'],dict(effort='low'))
        self.assertEqual(request.payload['input'][-2],dict(type='configuration_update',reasoning=dict(effort='high')))
        session.complete(request,completed(2))
        next_request=self.prepare(session,B)
        self.assertEqual(next_request.payload['input'][-2],dict(type='configuration_update',reasoning=dict(effort='low')))

    def test_invalid_replacement_and_capacity_preserve_old_session(self):
        session=ResponsesReasoningSession();first=self.prepare(session);session.complete(first,completed())
        before=session.snapshot()
        for identity,policy in (('invalid',POLICY),(B,'guess')):
            with self.subTest(identity=identity),self.assertRaises(ValueError):self.prepare(session,identity,policy)
        self.assertEqual(session.snapshot(),before)
        session.max_request_bytes=10
        with self.assertRaises(ValueError):self.prepare(session,B)
        self.assertEqual(session.snapshot()['previous_response_id'],'resp_1')
        self.assertEqual(session.snapshot()['status'],'ready')
        session.max_input_tokens=1200
        with self.assertRaises(ResponsesReasoningError):self.prepare(session,'')

    def test_selected_continuation_cannot_fall_back_to_full_history_append(self):
        session=ResponsesReasoningSession();first=self.prepare(session);session.complete(first,completed())
        before=session.snapshot()
        with self.assertRaises(ValueError):session.prepare(payload(),base_effort='low',navigation_identity=A,navigation_policy=POLICY)
        self.assertEqual(session.snapshot(),before)


if __name__=='__main__':unittest.main()
