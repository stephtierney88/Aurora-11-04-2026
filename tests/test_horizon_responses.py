"""Dormant retained-horizon core, matched chains and rejection/ownership evidence."""
import copy
import itertools
import json
import unittest

import aurora_horizon_bundle as bundle
from aurora_horizon_context import preview_horizon_context, horizon_request_identity
from aurora_responses_reasoning import ResponsesReasoningSession, ResponsesReasoningError, ASTRA_MODEL
from aurora_context_accounting import inspect_payload
from test_aurora_responses_reasoning import completed

POLICY = 'fresh_chain_on_change'


def prepared(mode='full', text='NEAR_A', rows=5, enabled=True):
    if mode=='legacy':return dict(messages=[],audit=dict(mode='legacy'))
    source=bundle.from_task_document(dict(goals_list=[],pinned_immediate_actions=['BASE_A']),
        extension=bundle.create_extension(near=[bundle.new_extension_entry(text)]))
    preview=preview_horizon_context(source,view=mode,extension_enabled=enabled,rows_per_bucket=rows)
    return dict(messages=[dict(role='system',content=preview['text'])],audit=dict(preview,mode=mode))


def payload(messages):
    return dict(model=ASTRA_MODEL,messages=messages)


class HorizonResponsesTests(unittest.TestCase):
    def test_identity_binds_source_text_options_and_eligibility_not_request_metadata(self):
        p=prepared();before=copy.deepcopy(p);identity=horizon_request_identity(p)
        p['audit'].update(request_id='another',assembled=True,status='assembled',pinned_projections=[{'removed_chars':44}])
        self.assertEqual(horizon_request_identity(p),identity)
        for key,value in [('source_version','f'*64),('extension_enabled',False)]:
            q=copy.deepcopy(before);q['audit'][key]=value
            self.assertNotEqual(horizon_request_identity(q),identity)
        q=copy.deepcopy(before);q['audit']['options']['rows_per_bucket']=4
        self.assertNotEqual(horizon_request_identity(q),identity)
        self.assertEqual(horizon_request_identity(prepared('legacy')),'')

    def test_malformed_identity_or_hidden_payload_rejects_without_repair(self):
        mutations=[lambda p:p['messages'][0].update(content='changed'),
            lambda p:p['messages'][0].update(role='assistant'),
            lambda p:p['messages'].append(dict(role='user',content='hidden')),
            lambda p:p['audit'].update(source_version='unknown'),
            lambda p:p['audit'].update(mode='legacy'),
            lambda p:p['audit'].update(mode='collapsed'),
            lambda p:p['audit'].update(extension_enabled=1),
            lambda p:p['audit']['options'].update(extra=True),
            lambda p:p['audit']['options'].update(rows_per_bucket=True)]
        for mutate in mutations:
            p=prepared();mutate(p);before=copy.deepcopy(p)
            with self.assertRaises(ValueError):horizon_request_identity(p)
            self.assertEqual(p,before)

    def test_actual_candidates_unchanged_replace_remove_restore(self):
        session=ResponsesReasoningSession();retained={};p=prepared();replacement=prepared('collapsed',text='NEAR_B',rows=1)
        cases=[(prepared('legacy'),False),(p,False),(p,True),(replacement,False),
               (prepared('legacy'),False),(prepared('legacy'),True),(p,False)]
        for number,(candidate,linked) in enumerate(cases,1):
            messages=candidate['messages'] or [dict(role='system',content='LEGACY_BASE')]
            current=[dict(role='user',content='CURRENT_'+str(number))]
            request=session.prepare(payload(messages+current),base_effort='low',current_messages=current,
                horizon_identity=horizon_request_identity(candidate),horizon_policy=POLICY)
            self.assertEqual(bool(request.payload.get('previous_response_id')),linked)
            effective=retained.get(request.payload.get('previous_response_id'),[])+request.payload['input']
            serialized=json.dumps(effective)
            expected=candidate['messages'][0]['content'] if candidate['messages'] else 'LEGACY_BASE'
            self.assertEqual(serialized.count(json.dumps(expected)[1:-1]),1)
            self.assertEqual(inspect_payload(request.payload)['inherited_context_unknown'],linked)
            if linked:self.assertNotIn(expected,json.dumps(request.payload))
            self.assertFalse(session.snapshot()['last_request']['context_transition']['remote_history_deleted'])
            session.complete(request,completed(number));retained['resp_'+str(number)]=effective
        self.assertEqual(session.snapshot()['horizon_reseeds'],4)

    def test_all_64_independent_component_combinations_share_one_chain_decision(self):
        combinations=list(itertools.product((False,True),repeat=3))
        for old,new in itertools.product(combinations,repeat=2):
            with self.subTest(old=old,new=new):
                session=ResponsesReasoningSession();retained=[]
                for index,flags in enumerate((old,new),1):
                    keys=('navigation','card','horizon')
                    args={key+'_identity':str(i+1)*64 if active else '' for i,(key,active) in enumerate(zip(keys,flags))}
                    args.update({key+'_policy':POLICY for key in keys})
                    current=[dict(role='user',content='CURRENT_'+str(index))]
                    messages=[dict(role='system',content='MARKER_'+key) for key,active in zip(keys,flags) if active]+current
                    request=session.prepare(payload(messages),base_effort='low',current_messages=current,**args)
                    linked=index==2 and old==new
                    self.assertEqual(bool(request.payload.get('previous_response_id')),linked)
                    retained=(retained if linked else [])+request.payload['input']
                    for key,active in zip(keys,flags):self.assertEqual(json.dumps(retained).count('MARKER_'+key),int(active))
                    session.complete(request,completed(index))

    def test_changed_horizon_reseeds_even_when_other_components_unchanged(self):
        session=ResponsesReasoningSession()
        args=dict(navigation_identity='1'*64,navigation_policy=POLICY,card_identity='2'*64,card_policy=POLICY,horizon_policy=POLICY)
        first=session.prepare(payload([dict(role='user',content='FIRST')]),base_effort='low',horizon_identity='3'*64,**args)
        session.complete(first,completed())
        second=session.prepare(payload([dict(role='user',content='NEW')]),base_effort='low',horizon_identity='4'*64,**args)
        self.assertNotIn('previous_response_id',second.payload)
        self.assertEqual(session.snapshot()['horizon_identity'],'3'*64)
        session.complete(second,completed(2));state=session.snapshot()
        self.assertEqual((state['navigation_reseeds'],state['card_reseeds'],state['horizon_reseeds']),(0,0,1))

    def test_default_reject_and_explicit_removal_are_not_silent_resets(self):
        session=ResponsesReasoningSession();body=payload([dict(role='user',content='now')]);before=session.snapshot()
        with self.assertRaises(ResponsesReasoningError):session.prepare(body,base_effort='low',horizon_identity='a'*64)
        self.assertEqual(session.snapshot(),before)
        first=session.prepare(body,base_effort='low',horizon_identity='a'*64,horizon_policy=POLICY);session.complete(first,completed())
        before=session.snapshot()
        with self.assertRaises(ResponsesReasoningError):session.prepare(body,base_effort='low')
        self.assertEqual(session.snapshot(),before)
        removal=session.prepare(body,base_effort='low',horizon_policy=POLICY)
        self.assertNotIn('previous_response_id',removal.payload)

    def test_incremental_messages_required_for_selected_continuation(self):
        session=ResponsesReasoningSession();body=payload([dict(role='user',content='now')]);args=dict(horizon_identity='a'*64,horizon_policy=POLICY)
        first=session.prepare(body,base_effort='low',**args);session.complete(first,completed());before=session.snapshot()
        with self.assertRaisesRegex(ValueError,'incremental'):session.prepare(body,base_effort='low',**args)
        self.assertEqual(session.snapshot(),before)

    def test_failed_replacement_preserves_committed_identity_and_blocks_mode_changes(self):
        session=ResponsesReasoningSession();body=payload([dict(role='user',content='now')])
        first=session.prepare(body,base_effort='low',horizon_identity='a'*64,horizon_policy=POLICY);session.complete(first,completed())
        second=session.prepare(body,base_effort='low',horizon_identity='b'*64,horizon_policy=POLICY)
        session.fail(second,'timeout after submission');before=session.snapshot()
        self.assertEqual(before['horizon_identity'],'a'*64);self.assertTrue(before['completion_uncertain'])
        for identity in ('','a'*64,'b'*64):
            with self.assertRaises(ResponsesReasoningError):session.prepare(body,base_effort='low',horizon_identity=identity,horizon_policy=POLICY)
            self.assertEqual(session.snapshot(),before)

    def test_invalidation_and_reset_reject_late_success_without_replay(self):
        session=ResponsesReasoningSession();body=payload([dict(role='user',content='now')])
        pending=session.prepare(body,base_effort='low',horizon_identity='a'*64,horizon_policy=POLICY)
        session.invalidate('cancelled by owner');session.reset();before=session.snapshot()
        with self.assertRaises(ResponsesReasoningError):session.complete(pending,completed())
        session.fail(pending,'late error');self.assertEqual(session.snapshot(),before)

    def test_bad_response_never_commits_new_identity(self):
        session=ResponsesReasoningSession();body=payload([dict(role='user',content='now')])
        request=session.prepare(body,base_effort='low',horizon_identity='a'*64,horizon_policy=POLICY)
        with self.assertRaises(ResponsesReasoningError):session.complete(request,completed(status='incomplete'))
        self.assertEqual(session.snapshot()['horizon_identity'],'')
        session.fail(request,'incomplete');self.assertTrue(session.snapshot()['completion_uncertain'])

    def test_effort_restore_and_context_budget_do_not_reset_implicitly(self):
        session=ResponsesReasoningSession(max_input_tokens=2000);body=payload([dict(role='user',content='now')])
        first=session.prepare(body,base_effort='low',horizon_identity='a'*64,horizon_policy=POLICY);session.complete(first,completed())
        second=session.prepare(dict(body,reasoning_effort='high'),base_effort='low',horizon_identity='b'*64,horizon_policy=POLICY)
        self.assertTrue(second.configuration_update_sent);self.assertEqual(second.payload['reasoning']['effort'],'low')
        session.complete(second,completed(2,usage={'input_tokens':2000}));before=session.snapshot()
        with self.assertRaisesRegex(ResponsesReasoningError,'budget'):session.prepare(body,base_effort='low',horizon_policy=POLICY)
        self.assertEqual(session.snapshot(),before)

    def test_invalid_policy_and_identity_leave_no_pending_request(self):
        for identity,policy in [('bad',POLICY),(None,POLICY),('a'*64,'automatic'),('A'*64,POLICY)]:
            session=ResponsesReasoningSession();before=session.snapshot()
            with self.assertRaises(ValueError):session.prepare(payload([]),base_effort='low',horizon_identity=identity,horizon_policy=policy)
            self.assertEqual(session.snapshot(),before)

    def test_process_local_restart_does_not_restore_provider_identity(self):
        old=ResponsesReasoningSession();body=payload([dict(role='user',content='now')]);args=dict(horizon_identity='a'*64,horizon_policy=POLICY)
        first=old.prepare(body,base_effort='low',**args);old.complete(first,completed())
        new=ResponsesReasoningSession();request=new.prepare(body,base_effort='low',**args)
        self.assertNotIn('previous_response_id',request.payload);self.assertEqual(new.snapshot()['horizon_identity'],'')


if __name__=='__main__':unittest.main()
