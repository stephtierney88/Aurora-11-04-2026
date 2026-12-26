"""Guarded production-request accounting and shared-setting contracts; no native/API I/O."""
import json
import offline_continuation_smoke as continuation

SCENARIOS=r'''
    import copy
    import aurora_execution_evidence as transport_evidence
    operator('CANCEL_ACTIVE_WORK()')
    runtime.RUNTIME_SETTING_LOCKS['execution']=False
    runtime.RUNTIME_SETTING_LOCKS['live']=False
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=True
    runtime.MODEL_TRANSPORT='chat_completions'
    runtime.INCLUDE_AGENT_STATE_SNAPSHOT=True
    while not runtime.get_input_queue_store().empty():runtime.get_input_queue_store().get_nowait()
    reply[0]='Accounting fixture complete. No desktop action requested.'
    provider_mode[0]='normal'
    packets=[]
    def measured_provider(packet,token):
        token.check()
        transport_evidence.instrumented()
        transport_evidence.attempt(packet['payload'],'chat_completions','api_key')
        packets.append(copy.deepcopy(packet['payload']))
        body=dict(model='fixture-provider',usage={'prompt_tokens':1234,'completion_tokens':20,'total_tokens':1254,
            'prompt_tokens_details':{'cached_tokens':1000}},choices=[{'message':{'content':reply[0]}}])
        transport_evidence.response(status=200,body=body)
        return SimpleNamespace(status_code=200,json=lambda:body),'api_key','guarded fixture'
    runtime.perform_model_http_request=measured_provider
    check('accounting mode setter uses shared receipt',operator('SET_CONTEXT_ACCOUNTING(request)')['success'])
    limits='{"gpt-6.1-sol":{"context_tokens":10000,"output_reserve":2000}}'
    check('per-model JSON declarations survive command parsing',operator('SET_CONTEXT_MODEL_LIMITS('+limits+')')['success'])
    check('advisory setter uses shared receipt',operator('SET_COMPACTION_ADVISORY_PERCENT(80)')['success'])
    check('explicit message policy selectable for audit',operator('SET_MESSAGE_POLICY_MODE(explicit)')['success'])
    runtime.MAX_TEXT_CONTEXT_MESSAGES=2
    with runtime.HISTORY_LOCK:
        rows=runtime.get_chat_history_store();rows.clear()
        for identity,policy,exemption in [('audit-old',{},'Pinned'),('audit-always',{'inclusion':'always','placement':'prefix'},'None'),
                                        ('audit-exclude',{'inclusion':'exclude'},'None'),('audit-new',{},'None')]:
            rows.append(dict(message_id=identity,role='user',timestamp=runtime.datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                Exemption=exemption,content=dict(type='text',text='selection private sentinel '+identity),context_policy=policy))
    from aurora_summary_runtime import workspace
    store=workspace(runtime)
    reference=store.create('reference private sentinel','Reference fixture')
    attached=store.create('attachment private sentinel','Attachment fixture')
    store.mutate(dict(op='attach',source_id=attached['id'],destination='pinned',expected_version=store.snapshot()['version']))
    before_calls=len(packets)
    check('accounting controls never trigger inference',len(packets)==before_calls)
    check('real worker performs measured accounting turn',input_turn('Describe the accounting fixture without taking actions.'))
    snapshot=runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']
    check('real request has frozen assembled prepared and wire snapshots',bool(snapshot and snapshot['assembled'] and snapshot['prepared'] and snapshot['wire']))
    check('request identity correlates with model request',snapshot['request_id']==runtime.runtime_state['last_prompt_diagnostics']['inference_request_id'])
    check('actual wire accounts every message',snapshot['wire']['messages']==len(packets[-1]['messages']))
    check('Init is a subset of the base system component',snapshot['assembled']['init_delivery']['mode']==runtime.INIT_DELIVERY_MODE and 'base_system_including_init' in snapshot['assembled']['components'])
    check('source attribution survives actual transport',all(row['component']!='unattributed_wire' for row in snapshot['wire']['rows']))
    selection=snapshot['assembled']['selection']
    generated_rows={row['component']:row for row in selection['generated']['rows']}
    check('generated components explain actual inclusion',generated_rows['working_memory']['reason']=='included' and (generated_rows['task_objective']['reason']=='included')==('task_objective' in snapshot['assembled']['components']))
    check('generated component identities reach observed wire',generated_rows['working_memory']['wire_status']=='observed_in_wire_payload')
    check('objective and inclusion omissions state actual gate',generated_rows['task_objective']['reason'] in {'included','objective_retention_disabled','empty_retained_objective','no_matching_running_task'} and generated_rows['prompt_inclusion']['reason'] in {'included','prompt_inclusion_disabled','offline_proof_not_ok','prompt_pin_additions_disabled','no_approved_prompt_pins'})
    history_rows={row['message_id']:row for row in selection['history']['rows']}
    source_rows={row['source_id']:row for row in selection['attachments']['rows']}
    check('old pin retained and protected but outside request window',history_rows['audit-old']['retained'] and history_rows['audit-old']['protection']['compaction'] and history_rows['audit-old']['reason']=='outside_text_recency_window')
    check('always prefix follows actual assembly and wire',history_rows['audit-always']['reason']=='explicit_always' and history_rows['audit-always']['wire_components_observed']==['history_prefix'])
    check('excluded row explanation agrees with wire',history_rows['audit-exclude']['reason']=='message_policy_exclude' and history_rows['audit-exclude']['wire_status']=='not_observed_in_wire_payload')
    check('reference-only file is not called attached or delivered',source_rows[reference['id']]['reason']=='reference_only' and source_rows[reference['id']]['wire_status']=='not_observed_in_wire_payload')
    check('pinned attachment frozen version and wire identity agree',source_rows[attached['id']]['reason']=='explicit_pinned_attachment' and source_rows[attached['id']]['wire_status']=='observed_in_wire_payload' and selection['attachments']['workspace_version']==store.snapshot()['version'])
    check('selection metadata contains no source bodies',all(text not in json.dumps(selection) for text in ['selection private sentinel','reference private sentinel','attachment private sentinel']))
    check('capacity provenance is an unverified operator declaration',snapshot['fullness']['capacity_provider_verified'] is False and snapshot['fullness']['provider_model_matches_requested'] is False and len(snapshot['fullness']['capacity_declaration_digest'])==64)
    from aurora_context_accounting import format_accounting_details
    check('existing accounting detail view shows reasons and protection',all(text in format_accounting_details(dict(latest=snapshot)) for text in ['CONTEXT SELECTION','outside_text_recency_window','protected against']))
    check('reported usage overrides estimate without removing cached tokens',snapshot['fullness']['input_tokens']==1234 and snapshot['usage']['cached_tokens']==1000 and snapshot['fullness']['basis']=='provider_reported')
    check('exact per-model capacity and reserve produce correct percentage',abs(snapshot['fullness']['input_percent']-12.34)<0.001 and snapshot['fullness']['output_reserve']==2000)
    check('threshold is display-only and uses available input budget',snapshot['fullness']['advisory_threshold_tokens']==6400 and snapshot['automatic_compaction'] is False and len(packets)==before_calls+1)
    check('accounting never enters provider body',not any(key.startswith('context_') or key in {'source_manifest','accounting'} for key in packets[-1]))
    lineage=snapshot['assembled']['init_lineage']
    check('Init lineage frozen in actual request accounting',lineage['inserted_chars']>=0 and lineage['scope'].startswith('Frozen assembled'))
    check('existing Init diagnostics agree with frozen actual substring',snapshot['assembled']['init_chars_in_base_system']==lineage['inserted_chars'] and runtime.runtime_state['last_prompt_diagnostics']['init_prompt_chars_used']==lineage['inserted_chars'])
    check('Init lineage appears once and in detail view','init_lineage' not in snapshot['prepared'] and 'init_lineage' not in snapshot['wire'] and 'INIT SOURCE' in format_accounting_details(dict(latest=snapshot)))
    frozen=copy.deepcopy(snapshot)
    check('capacity updates remain next-request settings',operator('SET_CONTEXT_MODEL_LIMITS({})')['success'])
    check('old request capacity remains frozen',runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']==frozen)
    operator('CANCEL_ACTIVE_WORK()')
    check('legacy mode remains selectable',operator('SET_CONTEXT_ACCOUNTING(legacy)')['success'])
    history_count=len(runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['recent'])
    check('legacy request still runs',input_turn('Legacy accounting fixture; respond once.'))
    check('legacy mode makes no new accounting record',len(runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['recent'])==history_count)
    operator('CANCEL_ACTIVE_WORK()')
    check('request mode can be restored',operator('SET_CONTEXT_ACCOUNTING(request)')['success'])
    check('unknown capacity request still runs',input_turn('Unknown capacity is not permission to stop or modify a request.'))
    check('unknown capacity never becomes a fabricated percent',runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']['fullness']['input_percent'] is None)
    before_limits=runtime.CONTEXT_MODEL_LIMITS
    from aurora_settings_registry import InvalidSettingValueError
    rejected=False
    try:operator('SET_CONTEXT_MODEL_LIMITS({"bad":{"context_tokens":-1}})')
    except InvalidSettingValueError:rejected=True
    check('invalid capacity fails before dispatch without a partial setting change',rejected and runtime.CONTEXT_MODEL_LIMITS==before_limits)
    operator('CANCEL_ACTIVE_WORK()')
    import aurora_context_selection as selection_module
    saved_observer=selection_module.history_selection
    def broken_observer(*args,**kwargs):raise ValueError('synthetic observer failure; no raw diagnostic content may leak')
    selection_module.history_selection=broken_observer
    try:
        check('selection observer failure never blocks existing inference',input_turn('Observer failure fixture; respond without actions.'))
        broken=runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']
        check('selection observer error stays explicit without raw text',broken['assembled']['selection']['error']=='ValueError' and broken['wire'] is not None and 'synthetic observer failure' not in json.dumps(broken))
    finally:selection_module.history_selection=saved_observer
    operator('CANCEL_ACTIVE_WORK()')
    saved_memory=runtime.INCLUDE_AGENT_STATE_SNAPSHOT; saved_scope=runtime.READBACK_SCOPE
    saved_retrieval=runtime.maybe_build_episodic_planning_context
    runtime.INCLUDE_AGENT_STATE_SNAPSHOT=False;runtime.READBACK_SCOPE='legacy'
    runtime.maybe_build_episodic_planning_context=lambda *a,**k:dict(used=False,reason='retrieval_failed',message='',error='private retrieval failure sentinel')
    try:
        check('omitted generators leave normal inference available',input_turn('Generated omission evidence fixture.'))
        record=runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest'];rows={row['component']:row for row in record['assembled']['selection']['generated']['rows']}
        check('snapshot switch omission explained',rows['working_memory']['reason']=='snapshot_disabled' and rows['working_memory']['wire_status']=='not_observed_in_wire_payload')
        check('readback scope omission explained',rows['command_readbacks']['reason']=='scope_not_reviewed')
        check('retrieval failure explained without private details',rows['retrieval']['reason']=='retrieval_failed' and 'private retrieval failure sentinel' not in json.dumps(record['assembled']['selection']))
    finally:
        runtime.INCLUDE_AGENT_STATE_SNAPSHOT=saved_memory;runtime.READBACK_SCOPE=saved_scope
        runtime.maybe_build_episodic_planning_context=saved_retrieval
    runtime.SEND_TO_MODEL=False
'''


def run_smoke():
    marker='    check("native/network guards never fired", not Path("forbidden-native-input.txt").exists())'
    fixture=continuation.SCENARIOS.replace(marker,SCENARIOS+'\n'+marker)
    continuation.harness.FIXTURE=continuation.CONTRACT_IMPORT_GUARD+continuation.CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+fixture
    return continuation.harness.run_smoke()


if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
