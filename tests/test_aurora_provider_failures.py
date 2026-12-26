import json
import unittest
from types import SimpleNamespace as NS
from aurora_provider_failures import (ProviderFailure, provider_failure, http_failure,
                                      failure_from_wire, failure_snapshot, exception_failure)
from aurora_chatgpt_auth import ChatGPTAuthError, provider_error
from aurora_chatgpt_transport import consume_events
from aurora_runtime_work import WorkToken
from aurora_delivery_receipts import TurnDelivery
from aurora_task_continuation import TaskContinuation
from aurora_execution_projection import inspection_snapshot, inspection_detail, normalize_inspection


def response(status, code=None, message='PRIVATE_BODY', **other):
    return NS(status_code=status, json=lambda: dict(error=dict(code=code,message=message,**other)))


def events(*items):
    for item in items:
        yield 'data: '+json.dumps(item)
        yield ''


class ProviderFailureTests(unittest.TestCase):
    def test_exact_http_overload_only(self):
        for status in (500,502,503):
            failure=http_failure(response(status,'server_is_overloaded'))
            self.assertTrue(failure.overload_candidate)
            self.assertFalse(failure.snapshot()['automatic_retry'])
        for status,code in [(429,'server_is_overloaded'),(401,'server_is_overloaded'),(403,'server_is_overloaded'),
                            (503,None),(503,'server_is_overloaded-extra'),(504,'server_is_overloaded'),
                            (200,'server_is_overloaded'),(400,'server_is_overloaded')]:
            self.assertFalse(http_failure(response(status,code)).overload_candidate,(status,code))
        self.assertFalse(provider_failure(code='server_is_overloaded',stage='inference',boundary='http_error',
                                          http_status=503,partial_output_observed=False).overload_candidate)

    def test_no_message_type_or_exception_substring_inference(self):
        self.assertFalse(http_failure(response(503,message='server_is_overloaded',type='server_is_overloaded')).overload_candidate)
        self.assertIsNone(exception_failure(RuntimeError('server_is_overloaded')))
        self.assertIsNone(exception_failure(ChatGPTAuthError('server_is_overloaded')))
        self.assertEqual(http_failure(response(503,'sk-fixture-private')).code,'unknown')

    def test_preflight_not_an_inference_recovery_candidate(self):
        error=provider_error(response(503,'server_is_overloaded'))
        self.assertEqual(error.provider_failure.stage,'preflight')
        self.assertFalse(error.provider_failure.overload_candidate)
        self.assertTrue(provider_error(response(503,'server_is_overloaded'),stage='inference').provider_failure.overload_candidate)

    def test_auth_quota_and_network_stay_distinct(self):
        for status,code,kind in [(401,'invalid_api_key','authentication'),(403,None,'authentication'),
                                 (429,'rate_limit_exceeded','rate_or_quota'),(400,'insufficient_quota','rate_or_quota')]:
            self.assertEqual(http_failure(response(status,code)).category,kind)
        failure=provider_failure(code='read_timeout',transport='chatgpt_subscription',stage='inference',boundary='network')
        self.assertEqual(failure.category,'network')
        self.assertIsNone(failure.partial_output_observed)
        self.assertFalse(failure.overload_candidate)

    def test_wire_round_trip_recomputes_flags_and_rejects_extras(self):
        failure=http_failure(response(503,'server_is_overloaded'))
        self.assertEqual(failure_from_wire(failure.snapshot()),failure)
        for changed in [dict(category='authentication'),dict(overload_candidate=False),dict(automatic_retry=True),
                        dict(http_status=True),dict(partial_output_observed=0),dict(extra='PRIVATE'),dict(code=[]),dict(schema='wrong')]:
            self.assertIsNone(failure_from_wire(dict(failure.snapshot(),**changed)),changed)
        self.assertEqual(failure_snapshot({'code':'server_is_overloaded'}),{})
        with self.assertRaises(ValueError): ProviderFailure(http_status=True)

    def failure_event(self,*prefix,kind='response.failed',output=None):
        failed=dict(error={'code':'server_is_overloaded','message':'PRIVATE_BODY'})
        if output is not None: failed['output']=output
        event=dict(type=kind,response=failed) if kind!='error' else dict(type='error',error=failed['error'])
        with self.assertRaises(ChatGPTAuthError) as caught:
            consume_events(events(*prefix,event),WorkToken(1))
        self.assertNotIn('PRIVATE_BODY',str(caught.exception))
        return caught.exception.provider_failure

    def test_structured_stream_failure_without_output_is_candidate(self):
        for kind in ('error','response.failed'):
            failure=self.failure_event({'type':'response.created','response':{'id':'fixture'}},kind=kind)
            self.assertTrue(failure.overload_candidate)
            self.assertEqual(failure.http_status,200)

    def test_partial_output_or_incomplete_never_a_candidate(self):
        for kind in ('response.output_text.delta','response.output_item.done','response.content_part.added','response.reasoning_summary_text.delta'):
            event={'type':kind,'delta':'PRIVATE_DELTA','output_index':0,'item':{}}
            failure=self.failure_event(event)
            self.assertTrue(failure.partial_output_observed)
            self.assertFalse(failure.overload_candidate)
            self.assertNotIn('PRIVATE',json.dumps(failure.snapshot()))
        self.assertFalse(self.failure_event(kind='response.incomplete').overload_candidate)
        self.assertFalse(self.failure_event(output=[{'text':'PRIVATE'}]).overload_candidate)

    def test_unknown_stream_activity_remains_unknown(self):
        failure=self.failure_event({'type':'future.provider.event','payload':'PRIVATE'})
        self.assertIsNone(failure.partial_output_observed)
        self.assertFalse(failure.overload_candidate)
        failure=self.failure_event(output={'malformed':'PRIVATE'})
        self.assertIsNone(failure.partial_output_observed)
        self.assertFalse(failure.overload_candidate)

    def test_mismatched_response_identity_is_not_an_overload_candidate(self):
        stream=events({'type':'response.created','response':{'id':'first'}},
                      {'type':'response.failed','response':{'id':'other','error':{'code':'server_is_overloaded'}}})
        with self.assertRaisesRegex(ChatGPTAuthError,'identity changed') as caught:
            consume_events(stream,WorkToken(1))
        self.assertIsNone(caught.exception.provider_failure)

    def test_malformed_http_data_cannot_classify(self):
        for body in [None,[],{'error':'server_is_overloaded'},{'error':{'message':'server_is_overloaded'}}]:
            failure=http_failure(NS(status_code=503,json=lambda:body))
            self.assertEqual(failure.code,'unknown')
            self.assertFalse(failure.overload_candidate)

    def test_delivery_task_inspector_keep_failure_correlated(self):
        task=TaskContinuation()
        task.reserve(max_turns=3,max_seconds=60,max_reported_tokens=100,unknown_usage_policy='stop')
        task_id=task.snapshot()['task_id']
        writes=[]
        delivery=TurnDelivery(lambda event,**row:writes.append(row),[dict(request_id='r',message_id='m',client_id='c')],
                             observer=task.record_request_progress)
        delivery.task_id=task_id
        delivery.emit('preparing',model='fixture-model')
        delivery.emit('submitted')
        failure=http_failure(response(503,'server_is_overloaded')).snapshot()
        delivery.provider_failure=failure
        delivery.emit('failed',reason='No automatic retry.')
        task.record_request(task_id,delivery.inference_request_id,started=True,phase='failed',model=delivery.model,provider_failure=failure)
        state=task.snapshot(include_progress=True)
        self.assertEqual(state['accounting']['request_failures'],1)
        self.assertEqual(state['accounting']['usage']['total_tokens']['unknown_requests'],1)
        self.assertEqual(state['stop_reason'],'usage_unknown')
        self.assertEqual(writes[-1]['provider_failure'],failure)
        snap=inspection_snapshot(dict(continuation=dict(mode='bounded',active_task=state)))
        snap=normalize_inspection(snap)
        detail=inspection_detail(snap,'requests',delivery.inference_request_id)
        self.assertEqual(detail['latest_request_in_snapshot']['provider_failure'],failure)
        task.reserve(max_turns=3,max_seconds=60,operator_input=True)
        self.assertFalse(task.record_request(task_id,'stale',started=True,phase='failed',provider_failure=failure))
        self.assertEqual(task.snapshot()['accounting']['request_failures'],0)


if __name__=='__main__':unittest.main()
