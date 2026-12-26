"""Real command worker, fake provider: frozen paired context preparation/application."""
import json
import offline_continuation_smoke as continuation

SCENARIOS=r'''
    import copy
    from aurora_summary_context import encode_command, history_version
    from aurora_summary_runtime import workspace
    runtime.RUNTIME_SETTING_LOCKS['live']=False
    runtime.RUNTIME_SETTING_LOCKS['execution']=False
    runtime.RUNTIME_SETTING_LOCKS['live_init']=False
    runtime.SEND_TO_MODEL=False
    runtime.MODEL_WORK.cancel('start isolated coordination fixtures')
    summary_calls=[];failure_mode=['normal']
    def paired_provider(packet,token):
        token.check();summary_calls.append(copy.deepcopy(packet['payload']))
        if failure_mode[0]=='second_error' and len(summary_calls)%2==0:
            return SimpleNamespace(status_code=503,text='fixture unavailable'),'api_key','fixture'
        if failure_mode[0]=='cancel':runtime.MODEL_WORK.cancel('paired fixture cancellation')
        return SimpleNamespace(status_code=200,json=lambda:dict(model='fixture-astra',usage={'total_tokens':42},
            choices=[{'finish_reason':'stop','message':{'content':'Frozen candidate '+str(len(summary_calls))+'.'}}])),'api_key','fixture'
    runtime.perform_model_http_request=paired_provider
    def fresh_pair_history():
        with runtime.GOAL_LOCK,runtime.HISTORY_LOCK:
            rows=[dict(role='user',content={'type':'text','text':text},Exemption=exemption)
                for text,exemption in [('original work','None'),('keep init','Init'),('keep pin','Pinned'),('latest work','None')]]
            runtime.ensure_message_ids(rows);runtime.get_chat_history_store()[:]=rows
            runtime.update_pinned_information()
            return copy.deepcopy(runtime.get_chat_history_store())
    def paired_result(command):
        receipt=operator(command)
        return receipt['history_command_results'][0]
    before=fresh_pair_history()
    preview=paired_result(encode_command('AURORA_COMPACTION',coordinated=True,preview_only=True))
    check('pair preview performs no inference',preview['success'] and preview['planned_model_calls']==2 and not summary_calls)
    pair=paired_result(encode_command('AURORA_COMPACTION',coordinated=True))
    check('worker returns complete pair',pair['success'] and pair['effect_status']=='reference_only')
    check('provider called twice with identical frozen source',len(summary_calls)==2 and summary_calls[0]['messages'][1]==summary_calls[1]['messages'][1])
    check('candidate instructions are independently focused',summary_calls[0]['messages'][0]!=summary_calls[1]['messages'][0])
    check('prepare retains authored history',[r for r in runtime.get_chat_history_store() if r.get('Exemption')!='PinnedInfo']==[r for r in before if r.get('Exemption')!='PinnedInfo'])
    command=encode_command('CONTEXT_SOURCE',op='apply_bundle',source_id=pair['source_id'],expected_version=pair['frozen_version'])
    applied=paired_result(command)
    check('worker publishes complete pair atomically',applied['success'] and applied['added_count']==2)
    check('both published candidates carry shared pair identity',sum(row.get('context_bundle_id')==pair['source_id'] for row in runtime.get_chat_history_store())==2)
    check('protected history survives coordinated publication',all(row in runtime.get_chat_history_store() for row in before if row['Exemption'] in {'Init','Pinned'}))
    check('pair application does not invoke provider',len(summary_calls)==2)
    repeated=paired_result(command)
    check('command replay cannot apply twice',not repeated['success'])
    before=fresh_pair_history()
    stale=paired_result(encode_command('AURORA_COMPACTION',coordinated=True))
    with runtime.GOAL_LOCK:runtime.agent_state.notes.append('new objective after preparation')
    stale_result=paired_result(encode_command('CONTEXT_SOURCE',op='apply_bundle',source_id=stale['source_id'],expected_version=stale['frozen_version']))
    check('worker rejects stale operational memory',not stale_result['success'] and 'Frozen context changed' in stale_result['reason'])
    check('stale rejection does not publish either candidate',not any(row.get('context_bundle_id')==stale['source_id'] for row in runtime.get_chat_history_store()))
    before=fresh_pair_history();failure_mode[0]='second_error'
    partial=paired_result(encode_command('AURORA_COMPACTION',coordinated=True))
    check('second provider failure leaves incomplete references only',not partial['success'] and len(partial.get('candidate_ids',{}))==1 and not partial.get('source_id'))
    check('partial failure preserves authored history',[r for r in runtime.get_chat_history_store() if r.get('Exemption')!='PinnedInfo']==[r for r in before if r.get('Exemption')!='PinnedInfo'])
    failure_mode[0]='cancel';before=fresh_pair_history()
    cancelled=paired_result(encode_command('AURORA_COMPACTION',coordinated=True))
    check('cancellation prevents complete pair',not cancelled['success'] and cancelled['cancelled'] and not cancelled.get('source_id'))
    check('cancellation preserves authored history',[r for r in runtime.get_chat_history_store() if r.get('Exemption')!='PinnedInfo']==[r for r in before if r.get('Exemption')!='PinnedInfo'])
    failure_mode[0]='normal'
    from aurora_summary_runtime import execute as execute_summary
    refused=execute_summary(runtime,'CONTEXT_SOURCE',[command.split('(',1)[1][:-1]],is_user=False)
    check('model cannot publish coordinated pair',not refused['success'] and 'operator' in refused['reason'].lower())
'''

def run_smoke():
    marker='    check("native/network guards never fired", not Path("forbidden-native-input.txt").exists())'
    fixture=continuation.SCENARIOS.replace(marker,SCENARIOS+'\n'+marker)
    continuation.harness.FIXTURE=continuation.CONTRACT_IMPORT_GUARD+continuation.CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+fixture
    return continuation.harness.run_smoke()

if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
