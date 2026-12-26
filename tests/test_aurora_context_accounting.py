import copy
import json
import unittest
from unittest.mock import patch
from aurora_context_accounting import (RequestAccounting,AccountingLedger,inspect_payload,source_manifest,
    normalize_limits,format_accounting_status,format_accounting_details)
from aurora_execution_evidence import TransportEvidence,observe_transport,attempt,response
from aurora_chatgpt_transport import subscription_payload
from aurora_settings_registry import coerce_setting_value


class ContextAccountingTests(unittest.TestCase):
    def payload(self):
        return dict(model='fixture-model',max_completion_tokens=100,messages=[
            dict(role='system',content='policy and Init'),dict(role='user',content='hello')])

    def record(self,**kwargs):
        return RequestAccounting(self.payload(),request_id='turn-fixture',
            limits='{"fixture-model":{"context_tokens":1000}}',advisory_percent=80,**kwargs)

    def test_all_input_sections_and_tools_count_once(self):
        payload=self.payload(); payload.update(instructions='extra instructions',tools=[{'type':'function','name':'f','description':'function description'}])
        original=copy.deepcopy(payload)
        sources=source_manifest(payload['messages'],{0:dict(component='system'),1:dict(component='history',message_id='m1')})
        data=inspect_payload(payload,sources)
        self.assertEqual(data['messages'],2)
        self.assertEqual(set(data['components']),{'system','history','instructions','tools'})
        self.assertEqual(sum(row['text_tokens'] for row in data['components'].values()),data['text_tokens'])
        self.assertEqual(data['estimated_input_tokens'],data['text_tokens']+data['framing_tokens'])
        self.assertEqual(data['rows'][1]['message_id'],'m1')
        self.assertEqual(payload,original)
        self.assertNotIn('policy and Init',json.dumps(data))

    def test_images_are_unknown_not_base64_text_tokens(self):
        payload=self.payload();payload['messages'][1]['content']=[dict(type='text',text='hello'),
            dict(type='image_url',image_url={'url':'data:image/png;base64,'+'A'*100000,'detail':'high'})]
        data=inspect_payload(payload)
        self.assertEqual(data['images'],1); self.assertIsNone(data['estimated_input_tokens'])
        self.assertLess(data['text_tokens'],100)
        self.assertNotIn('data:image',json.dumps(data))

    def test_stateful_delta_is_not_claimed_to_be_whole_context(self):
        payload={'model':'fixture-model','previous_response_id':'resp_old','input':[dict(role='user',content='latest')]}
        row=RequestAccounting(payload,request_id='stateful',limits='{"fixture-model":{"context_tokens":1000}}')
        self.assertTrue(row.snapshot()['prepared']['inherited_context_unknown'])
        self.assertIsNone(row.snapshot()['fullness']['input_percent'])
        row.response({'usage':{'input_tokens':500,'output_tokens':20,'input_tokens_details':{'cached_tokens':450}}})
        result=row.snapshot()
        self.assertEqual(result['fullness']['input_percent'],50)
        self.assertEqual(result['usage']['cached_tokens'],450)
        self.assertEqual(result['fullness']['basis'],'provider_reported')

    def test_actual_subscription_wire_omits_output_cap_and_preserves_sources(self):
        payload=self.payload();sources=source_manifest(payload['messages'],{0:{'component':'system'},1:{'component':'current'}})
        record=RequestAccounting(payload,request_id='subscription',sources=sources,
            limits='{"fixture-model":{"context_tokens":1000}}')
        wire,omitted=subscription_payload(payload)
        record.attempt(wire)
        data=record.snapshot()
        self.assertIn('max_completion_tokens',omitted)
        self.assertEqual(data['prepared']['output_limit'],100)
        self.assertIsNone(data['wire']['output_limit'])
        self.assertIsNone(data['fullness']['output_reserve'])
        self.assertEqual(set(data['wire']['components']),{'system','current'})

    def test_measured_fullness_advisory_and_cached_counts(self):
        row=self.record();row.attempt(self.payload())
        row.response({'model':'provider-version','usage':{'prompt_tokens':800,'completion_tokens':10,'prompt_tokens_details':{'cached_tokens':750}}})
        fill=row.snapshot()['fullness']
        self.assertEqual(fill['input_percent'],80)
        self.assertEqual(fill['output_reserve'],100)
        self.assertEqual(fill['headroom_tokens'],100)
        self.assertEqual(fill['advisory_threshold_tokens'],720)
        self.assertTrue(fill['advisory_reached'])
        self.assertFalse(row.snapshot()['automatic_compaction'])

    def test_explicit_planning_reserve_and_model_isolation(self):
        row=RequestAccounting(self.payload(),request_id='one',limits='{"fixture-model":{"context_tokens":1000,"output_reserve":200}}')
        row.attempt(dict(model='different-model',messages=[]))
        self.assertIsNone(row.snapshot()['fullness']['capacity'])
        other=self.payload();other.pop('max_completion_tokens')
        row.attempt(other);self.assertEqual(row.snapshot()['fullness']['output_reserve'],200)

    def test_close_fences_late_worker_and_settings_are_frozen(self):
        row=self.record();before=row.snapshot();row.close()
        row.attempt(dict(model='late',messages=[]));row.response({'usage':{'input_tokens':999}})
        after=row.snapshot()
        self.assertIsNone(after['wire']);self.assertIsNone(after['usage'])
        self.assertEqual(before['prepared'],after['prepared'])

    def test_transport_evidence_observes_actual_attempt_without_prompt_export(self):
        row=self.record();payload=self.payload();evidence=TransportEvidence(payload,accounting=row)
        with observe_transport(evidence):
            attempt(payload,'chat_completions','api_key')
            response(status=200,body={'usage':{'prompt_tokens':123,'completion_tokens':5}})
        self.assertEqual(row.snapshot()['attempts'],1)
        self.assertEqual(row.snapshot()['fullness']['input_tokens'],123)
        evidence.snapshot(close=True)
        with observe_transport(evidence):attempt(dict(model='late',messages=[]),'chat_completions','api_key')
        self.assertEqual(row.snapshot()['attempts'],1)
        self.assertNotIn('policy and Init',json.dumps(evidence.snapshot()))

    def test_unknown_missing_and_zero_usage_are_distinct(self):
        row=self.record();row.response({'usage':{'input_tokens':True,'output_tokens':'10'}})
        self.assertIsNone(row.snapshot()['usage']['input_tokens'])
        row.response({'usage':{'input_tokens':0}})
        self.assertEqual(row.snapshot()['fullness']['input_percent'],0)
        self.assertEqual(row.snapshot()['fullness']['basis'],'provider_reported')

    def test_wire_count_failure_never_falls_back_to_a_false_full_estimate(self):
        row=self.record();evidence=TransportEvidence(self.payload(),accounting=row)
        with patch.object(row,'attempt',side_effect=ValueError('private diagnostic text')):
            evidence.attempt(self.payload(),'chat_completions','api_key')
        self.assertIsNone(row.snapshot()['fullness']['input_percent'])
        self.assertEqual(row.snapshot()['accounting_error'],{'stage':'wire','error':'ValueError'})
        evidence.response(body={'usage':{'prompt_tokens':250}})
        self.assertEqual(row.snapshot()['fullness']['input_percent'],25)
        self.assertNotIn('private diagnostic text',json.dumps(row.snapshot()))

    def test_identical_payload_reuses_counts_but_never_mutable_snapshots(self):
        payload=self.payload();assembled=inspect_payload(payload)
        with patch('aurora_context_accounting.inspect_payload',side_effect=AssertionError('unexpected recount')):
            row=RequestAccounting(payload,request_id='reuse',assembled=assembled)
            row.attempt(payload)
        assembled['components'].clear();payload['messages'].clear()
        result=row.snapshot();self.assertEqual(result['wire']['messages'],2)
        self.assertTrue(result['assembled']['components'])
        result['wire']['components'].clear()
        self.assertTrue(row.snapshot()['wire']['components'])

    def test_limits_are_strict_and_registry_normalizes(self):
        for value in ['[]','{"*":{"context_tokens":10}}','{"a":{"context_tokens":true}}',
                      '{"a":{"context_tokens":10,"output_reserve":10}}','{"a":{"context_tokens":10,"secret":"bad"}}']:
            with self.subTest(value=value),self.assertRaises(ValueError):normalize_limits(value)
        self.assertEqual(coerce_setting_value('context.model_limits','{ "x": {"context_tokens": 2000} }'),'{"x":{"context_tokens":2000}}')
        self.assertEqual(coerce_setting_value('context.accounting','legacy'),'legacy')
        self.assertEqual(coerce_setting_value('context.compaction_advisory_percent','0'),0)

    def test_text_budget_and_unknown_content_do_not_claim_complete_estimate(self):
        with patch('aurora_context_accounting.MAX_TEXT_CHARS',2):
            data=inspect_payload(self.payload())
        self.assertFalse(data['tokenization_complete']);self.assertIsNone(data['estimated_input_tokens'])
        data=inspect_payload(dict(model='fixture',input=[{'type':'input_audio','audio':'encoded'}]))
        self.assertIsNone(data['estimated_input_tokens'])

    def test_same_text_different_sources_does_not_guess_on_delta(self):
        messages=[dict(role='user',content='same'),dict(role='user',content='same')]
        sources=source_manifest(messages,{0:dict(component='history',message_id='old'),1:dict(component='current',message_id='new')})
        full=inspect_payload(dict(messages=messages),sources)
        self.assertEqual([row['message_id'] for row in full['rows']],['old','new'])
        delta=inspect_payload(dict(input=messages[:1],previous_response_id='resp_1'),sources)
        self.assertEqual(delta['rows'][0]['component'],'ambiguous_source')
        self.assertEqual(delta['rows'][0]['message_id'],'')

    def test_ledger_is_bounded_and_auxiliary_does_not_replace_turn_display(self):
        ledger=AccountingLedger();turn=self.record();ledger.add(turn)
        ledger.add(RequestAccounting(self.payload(),request_id='aux',purpose='auxiliary'))
        self.assertEqual(ledger.snapshot()['latest']['request_id'],'turn-fixture')
        for i in range(15):ledger.add(RequestAccounting(self.payload(),request_id='aux'+str(i),purpose='auxiliary'))
        self.assertEqual(len(ledger.snapshot()['recent']),12)

    def test_ui_labels_snapshot_and_never_claims_auto_compaction(self):
        ledger=AccountingLedger();ledger.add(self.record());snapshot=ledger.snapshot()
        self.assertIn('snapshot, not live conversation',format_accounting_status(snapshot))
        self.assertIn('Auto-compaction off',format_accounting_status(snapshot))
        self.assertIn('Per-component numbers are local estimates',format_accounting_details(snapshot))


if __name__=='__main__':unittest.main()
