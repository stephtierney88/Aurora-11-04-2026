"""Production request/settings path, synthetic provider; no live input/capture/API."""
import json
import offline_continuation_smoke as continuation

SCENARIOS=r'''
try:
    import copy
    import aurora_execution_evidence as transport_evidence
    from aurora_message_card_reads import inspect_or_read
    runtime.RUNTIME_SETTING_LOCKS['execution']=False
    runtime.RUNTIME_SETTING_LOCKS['live']=False
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=True
    runtime.MODEL_TRANSPORT='chat_completions'
    runtime.TASK_CONTINUATION_MODE='legacy'
    runtime.MAX_TEXT_CONTEXT_MESSAGES=30
    packets=[]
    def measured_provider(packet,token):
        token.check();transport_evidence.instrumented()
        transport_evidence.attempt(packet['payload'],'chat_completions','api_key')
        packets.append(copy.deepcopy(packet['payload']))
        body=dict(model='fixture-provider',usage={'prompt_tokens':1200,'completion_tokens':10,'total_tokens':1210},
            choices=[{'message':{'content':'Fixture reply; no action.'}}])
        transport_evidence.response(status=200,body=body)
        return SimpleNamespace(status_code=200,json=lambda:body),'api_key','guarded fixture'
    runtime.perform_model_http_request=measured_provider
    original='Original detailed project evidence. '*800
    row=dict(message_id='projection-fixture',role='assistant',
        timestamp=runtime.datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),Exemption='None',
        content=dict(type='text',text=original),description='Short fixture description.',
        summary='Fixture summary with a remaining limitation.',preferred_view='original')
    with runtime.HISTORY_LOCK:
        rows=runtime.get_chat_history_store();rows.clear();rows.append(row)
    stored_before=copy.deepcopy(row)
    revision=inspect_or_read(rows,['projection-fixture'])['revision']
    options=dict(mode='selected',items=[dict(message_id='projection-fixture',revision=revision,view='summary')])
    config=json.dumps(options)
    check('shared setting accepts explicit raw JSON',operator('SET_CARD_PROJECTION('+config+')')['success'])
    check('production projected request dispatched',input_turn('Inspect selected evidence.'))
    packet=packets[-1]
    projected=[m for m in packet['messages'] if 'Aurora summary of retained assistant' in str(m.get('content'))]
    check('exact summary and pointers emitted once',len(projected)==1 and row['summary'] in projected[0]['content'] and 'READ_MESSAGE_CARD(' in projected[0]['content'])
    check('long original absent from emitted payload',original not in json.dumps(packet))
    check('stored original and metadata untouched',next(r for r in rows if r['message_id']=='projection-fixture')==stored_before)
    audit=runtime.runtime_state['last_card_projection']
    check('audit counts source and occurrence without bodies',audit['projected_occurrences']==1 and row['summary'] not in json.dumps(audit))
    snapshot=runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()
    assembled=snapshot['latest']['assembled']
    check('whole request accounting binds exact projection revision',assembled['card_projection']['rows'][0]['revision']==revision and
          any(r.get('card_source_revision')==revision for r in assembled['rows']))
    check('quoted JSON wrapper goes through shared setter',operator('SET_CARD_PROJECTION('+json.dumps('{"mode":"off"}')+')')['success'])
    check('off request dispatches',input_turn('Restore original context.'))
    check('off restores exact retained original',any(m.get('content')==original for m in packets[-1]['messages']))
    check('selection restored explicitly',operator('SET_CARD_PROJECTION('+config+')')['success'])
    row['summary']='Changed metadata after selection.'
    before=len(packets)
    input_turn('Stale selection must not send.')
    check('stale selection rejects before provider',len(packets)==before and runtime.runtime_state['last_model_turn_status']=='card_projection_rejected')
    check('original survives rejected preparation',row['content']['text']==original)
    runtime.MODEL_TRANSPORT='responses'
    input_turn('Unsupported retained Responses must not send.')
    check('retained Responses rejects without fallback',len(packets)==before and 'full-history' in runtime.runtime_state['last_card_projection']['reason'])
    runtime.MODEL_TRANSPORT='chat_completions'
    check('clear previous selection before frozen proof',operator('SET_CARD_PROJECTION({"mode":"off"})')['success'])
    import aurora_message_card_publication as cards
    from aurora_delivery_receipts import bind_response_origin, RESPONSE_ORIGIN_SCHEMA
    runtime.TASK_CONTINUATION=TaskContinuation(clock=lambda:clock[0])
    runtime.TASK_CONTINUATION.reserve(max_turns=20,max_seconds=120)
    old_task=runtime.TASK_CONTINUATION.snapshot()['task_id']
    request_id='turn-'+'c'*32
    delivery=SimpleNamespace(task_id=old_task,inference_request_id=request_id,model='fixture')
    runtime.TASK_CONTINUATION.record_request_progress(delivery,'responded')
    with runtime.TASK_CONTINUATION.response_command_scope(delivery):pass
    tracked=bind_response_origin([dict(message_id='frozen-fixture',role='assistant',Exemption='None',
        content=dict(type='text',text='Tracked original fixture. '*300),timestamp=row['timestamp'])],
        dict(schema=RESPONSE_ORIGIN_SCHEMA,task_id=old_task,inference_request_id=request_id,request_phase='responded',request_started=True))[0]
    with runtime.HISTORY_LOCK:
        rows.append(tracked)
        frozen=cards.freeze(runtime,dict(message_id='frozen-fixture',revision=inspect_or_read(rows,['frozen-fixture'])['revision'],scope='response_commands'),lambda:None)
        command=cards.encode_publication_command(frozen['freeze_id'],'runtime-frozen-proof',dict(summary='Acknowledged historical fixture summary.'))
    check('production publication command acknowledged',operator(command)['success'])
    published=next(r for r in rows if r.get('message_id')=='frozen-fixture')
    retained=copy.deepcopy(published)
    runtime.TASK_CONTINUATION=TaskContinuation(clock=lambda:clock[0])
    options=dict(mode='selected',completion_evidence='current_or_frozen',items=[dict(message_id='frozen-fixture',
        revision=inspect_or_read(rows,['frozen-fixture'])['revision'],view='summary')])
    check('shared setting opts into frozen evidence',operator('SET_CARD_PROJECTION('+json.dumps(options)+')')['success'])
    check('production assembly accepts verified prior-task evidence',input_turn('Inspect acknowledged prior-task card.'))
    audit=runtime.runtime_state['last_card_projection']
    check('production audit uses frozen source without restoring task',audit['rows'][0]['completion_evidence']['source']=='frozen_publication'
        and runtime.TASK_CONTINUATION.snapshot().get('task_id')!=old_task)
    check('historical summary emitted and original remains retained',any(retained['summary'] in str(m.get('content')) for m in packets[-1]['messages'])
        and next(r for r in rows if r.get('message_id')=='frozen-fixture')==retained)
    check('native/network guard remained untriggered',not Path('forbidden-native-input.txt').exists())
    proof=dict(status='passed',checks=checks,synthetic_requests=len(packets),real_api_calls=0,native_input_calls=0,real_capture_calls=0,
        limits='Full-history production assembly with synthetic provider and lost-current-ledger frozen proof. Retained Responses, live quality and automatic session restoration remain unqualified.')
finally:
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=False
    runtime.set_agent_running(False)
    worker.join(2)
    assert not worker.is_alive(), 'Owned command worker did not stop'
    assert not runtime.MODEL_IO.busy, 'Owned model worker did not stop'
Path('proof.json').write_text(json.dumps(dict(proof,owned_threads_stopped=True),indent=2),encoding='utf-8')
'''


def run_smoke():
    prefix=continuation.SCENARIOS.split('try:\n    runtime.init_prompt = unique_init',1)[0]
    continuation.harness.FIXTURE=continuation.CONTRACT_IMPORT_GUARD+continuation.CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+prefix+SCENARIOS
    return continuation.harness.run_smoke()


if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
