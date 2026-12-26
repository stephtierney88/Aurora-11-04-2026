"""Guarded real request/command/accounting paths with selected navigation metadata."""
import json
import offline_continuation_smoke as continuation

SCENARIOS=r'''
    import copy
    from unittest.mock import patch
    import aurora_execution_evidence as transport_evidence
    from aurora_navigation_context import configuration_from_preview, DEFAULT_CONFIG
    from aurora_navigation_card import preview_workspace_navigation, preview_archive_navigation
    from aurora_summary_runtime import workspace
    from aurora_transcript_store import TranscriptStore
    from aurora_transcript_archive import TranscriptArchive
    operator('CANCEL_ACTIVE_WORK()')
    runtime.RUNTIME_SETTING_LOCKS['execution']=False;runtime.RUNTIME_SETTING_LOCKS['live']=False
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=True
    runtime.MODEL_TRANSPORT='chat_completions';runtime.CONTEXT_ACCOUNTING_MODE='request'
    while not runtime.get_input_queue_store().empty():runtime.get_input_queue_store().get_nowait()
    provider_mode[0]='normal';reply[0]='Navigation fixture complete without actions.';packets=[]
    def measured_provider(packet,token):
        token.check();transport_evidence.instrumented();transport_evidence.attempt(packet['payload'],'chat_completions','api_key')
        packets.append(copy.deepcopy(packet['payload']))
        body=dict(model='fixture-provider',usage=dict(prompt_tokens=1234,completion_tokens=20),choices=[dict(message=dict(content=reply[0]))])
        transport_evidence.response(status=200,body=body)
        return SimpleNamespace(status_code=200,json=lambda:body),'api_key','guarded fixture'
    runtime.perform_model_http_request=measured_provider
    store=workspace(runtime);reference=store.create('PRIVATE_NAV_BODY','Navigation target',description='Selected map metadata')
    attached=store.create('PINNED_BODY_SENTINEL','Explicit attachment')
    store.mutate(dict(op='attach',source_id=attached['id'],destination='pinned',expected_version=store.snapshot()['version']))
    preview=preview_workspace_navigation(store,[reference['id'],attached['id']]);config=configuration_from_preview(preview)
    before_files={str(p):p.read_bytes() for p in store.root.rglob('*') if p.is_file()}
    count=len(packets)
    receipt=operator('SET_NAVIGATION_CONTEXT('+json.dumps(config)+')')
    check('navigation setting uses shared successful readback',receipt['success'] and receipt['setting_results'][0]['value']==config)
    check('configuration performs no inference or source writes',len(packets)==count and before_files=={str(p):p.read_bytes() for p in store.root.rglob('*') if p.is_file()})
    check('shared model access remains operator gated',not runtime.execute_registered_setting_command('SET_NAVIGATION_CONTEXT',[DEFAULT_CONFIG],is_user=False)['success'])
    runtime.RUNTIME_SETTING_LOCKS['execution']=True
    check('shared execution lock rejects change',not runtime.execute_registered_setting_command('SET_NAVIGATION_CONTEXT',[DEFAULT_CONFIG],is_user=True)['success'])
    runtime.RUNTIME_SETTING_LOCKS['execution']=False
    check('selected cards run through production request path',input_turn('Read the selected navigation map without actions.'))
    payload=packets[-1];record=runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest'];audit=record['assembled']['navigation_context']
    check('exact preview text enters one user context message',payload['messages'][1]==dict(role='user',content=preview['text']) and sum(m.get('content')==preview['text'] for m in payload['messages'])==1)
    check('navigation source bodies are not loaded','PRIVATE_NAV_BODY' not in json.dumps(payload))
    check('existing pinned attachments remain present','PINNED_BODY_SENTINEL' in json.dumps(payload))
    check('source labels stay aligned after new insertion','attached_pinned' in record['wire']['components'] and 'navigation_card' in record['wire']['components'])
    check('frozen inclusion contains exact source and text digest',audit['assembled'] and audit['source']==preview['source'] and audit['text_sha256']==preview['text_sha256'])
    generated={r['component']:r for r in record['assembled']['selection']['generated']['rows']}
    check('wire observation stays separate from provider use',generated['navigation_card']['wire_status']=='observed_in_wire_payload' and audit['provider_use']=='unknown')
    check('accounting counts every actual input',record['wire']['messages']==len(payload['messages']) and record['wire']['components']['navigation_card']['text_tokens']>0)
    check('diagnostics remain out of provider body','navigation_context' not in payload and 'configuration_sha256' not in json.dumps(payload))
    check('existing accounting details explain navigation','NAVIGATION CONTEXT' in runtime.format_accounting_details(dict(latest=record)) if hasattr(runtime,'format_accounting_details') else 'NAVIGATION CONTEXT' in __import__('aurora_context_accounting').format_accounting_details(dict(latest=record)))
    check('request local cards are not saved into history',not any(preview['text'] in str(r.get('content','')) for r in runtime.get_chat_history_store()))
    frozen=copy.deepcopy(record);store.create('new body','New index version')
    count=len(packets);input_turn('Stale selected source must not silently change.')
    check('stale version rejects before provider call',len(packets)==count and runtime.runtime_state['last_navigation_context']['reason']=='source_unavailable_or_changed')
    check('rejected request retains earlier frozen accounting',runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']==frozen)
    check('stale failure stops automatic continuation',not runtime.maybe_run_due_inference_turn() and len(packets)==count)
    preview=preview_workspace_navigation(store,[reference['id'],attached['id']],options={'max_cards':1})
    config=configuration_from_preview(preview);operator('SET_NAVIGATION_CONTEXT('+config+')')
    input_turn('Explicit source omission should block this fixture.')
    check('partial omission rejects before inference',len(packets)==count and runtime.runtime_state['last_navigation_context']['reason']=='selected_sources_omitted')
    config=configuration_from_preview(preview,omission_policy='allow');operator('SET_NAVIGATION_CONTEXT('+config+')')
    check('deliberately allowed partial selection runs',input_turn('Use the explicitly partial navigation map.'))
    partial=runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']['assembled']['navigation_context']
    check('partial inclusion exposes exact omitted ID',partial['coverage']['omitted']==1 and partial['coverage']['omissions']==preview['coverage']['omissions'])
    count=len(packets)
    with patch.object(runtime,'prepare_navigation',side_effect=runtime.WorkCancelled('synthetic navigation cancellation')):input_turn('Cancel during navigation preparation.')
    check('preparation cancellation sends no provider request',len(packets)==count and runtime.runtime_state['last_model_turn_status']=='cancelled')
    runtime.MODEL_TRANSPORT='responses';input_turn('Inherited-context lane remains gated.')
    check('linked Responses rejects without billing fallback',len(packets)==count and runtime.runtime_state['last_navigation_context']['reason']=='requires_full_context_transport')
    runtime.MODEL_TRANSPORT='chat_completions'
    original_base=runtime.build_base_system_prompt
    def switch_lane_during_assembly(*args,**kwargs):
        runtime.MODEL_TRANSPORT='responses'
        return original_base(*args,**kwargs)
    with patch.object(runtime,'build_base_system_prompt',side_effect=switch_lane_during_assembly):
        input_turn('A route change after preparation must still reject before linked dispatch.')
    check('late route change cannot bypass full-history fence',len(packets)==count and 'current route changed before dispatch' in runtime.runtime_state['last_response_summary'])
    runtime.MODEL_TRANSPORT='chat_completions'
    archive_store=TranscriptStore(Path.cwd()/'synthetic-navigation-journal');archive_store.append('fixture','test',dict(text='PRIVATE_ARCHIVE_BODY'))
    archive=TranscriptArchive(archive_store.root);sid=archive.seal('fixture')['segment']['handle']['segment_id']
    archive_preview=preview_archive_navigation(archive,'fixture',[sid]);archive_config=configuration_from_preview(archive_preview)
    operator('SET_NAVIGATION_CONTEXT('+archive_config+')')
    check('archive cards share actual request path',input_turn('Read the selected archive metadata.'))
    check('archive exact text included without bodies',packets[-1]['messages'][1]['content']==archive_preview['text'] and 'PRIVATE_ARCHIVE_BODY' not in json.dumps(packets[-1]))
    operator('SET_NAVIGATION_CONTEXT('+DEFAULT_CONFIG+')');operator('SET_CONTEXT_ACCOUNTING(legacy)')
    check('off plus legacy accounting retains inference',input_turn('Return to ordinary context behavior.'))
    check('off contributes no navigation text',not any('aurora_navigation_card_v1' in str(m.get('content','')) for m in packets[-1]['messages']) and runtime.runtime_state['last_navigation_context']['status']=='off')
    runtime.SEND_TO_MODEL=False
'''


def run_smoke():
    marker='    check("native/network guards never fired", not Path("forbidden-native-input.txt").exists())'
    fixture=continuation.SCENARIOS.replace(marker,SCENARIOS+'\n'+marker)
    continuation.harness.FIXTURE=continuation.CONTRACT_IMPORT_GUARD+continuation.CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+fixture
    return continuation.harness.run_smoke()


if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
