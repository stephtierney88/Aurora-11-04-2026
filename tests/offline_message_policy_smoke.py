"""Production request/command/retention fixtures with native and network guards."""
import json
import offline_continuation_smoke as continuation

SCENARIOS=r'''
    import copy
    import aurora_message_policy as policies
    from aurora_history_controls import message_revision
    operator('CANCEL_ACTIVE_WORK()')
    runtime.RUNTIME_SETTING_LOCKS['execution']=False
    runtime.RUNTIME_SETTING_LOCKS['live']=False
    runtime.CHECK_UMSGS_DECAY=runtime.CHECK_IMSGS_DECAY=False
    while not runtime.get_input_queue_store().empty():runtime.get_input_queue_store().get_nowait()
    store=runtime.get_chat_history_store()
    def item(identity,text,**extra):
        return dict(message_id=identity,role='user',timestamp='2026-11-01 12:00:00',Exemption='None',content={'type':'text','text':text},**extra)
    store[:]=[item('policy_old','POLICY_PREFIX_SENTINEL'),item('policy_middle','POLICY_MIDDLE_SENTINEL'),
              item('policy_excluded','POLICY_EXCLUDED_SENTINEL'),item('policy_tail','POLICY_TAIL_SENTINEL')]
    original_ids=[r['message_id'] for r in store]
    def policy(identity,value):
        row=next(r for r in store if r.get('message_id')==identity)
        return operator('SET_MESSAGE_POLICY('+identity+','+message_revision(row)+','+json.dumps(value,separators=(',',':'))+')')
    check('shared raw JSON policy mutation',policy('policy_old',dict(inclusion='always',placement='prefix',decay_minutes=-1,protect_clear=True))['success'])
    read=operator('SHOW_MESSAGE_POLICY(policy_old)')['history_command_results'][0]
    check('legacy stores overrides without applying',read['message_policy']['mode']=='legacy' and read['message_policy']['effective']['inclusion']=='inherit')
    check('mutation actor recorded',store[0]['policy_modified_by']=='operator')
    check('explicit mode enabled through shared setting receipt',operator('SET_MESSAGE_POLICY_MODE(explicit)')['success'])
    check('exclude and tail policies set',policy('policy_excluded',{'inclusion':'exclude'})['success'] and policy('policy_tail',{'placement':'tail'})['success'])
    stale=operator('SET_MESSAGE_POLICY(policy_old,'+'0'*64+',{})')
    check('stale policy rejected atomically',not stale['success'] and store[0]['context_policy']['placement']=='prefix')
    check('policy never changes original message order or role',[r['message_id'] for r in store if r.get('message_id') in original_ids]==original_ids and all(r['role']=='user' for r in store if r.get('message_id') in original_ids))
    runtime.MAX_TEXT_CONTEXT_MESSAGES=2
    selected=runtime._select_recent_prompt_history_from_store([r for r in store if r.get('message_id') in original_ids])
    check('always bypasses recent cap while exclude stays out',[r['message_id'] for r in selected]==['policy_old','policy_tail'])
    runtime.MAX_TEXT_CONTEXT_MESSAGES=30
    sent=[]
    def provider_policy(packet,token):
        token.check();sent.append(copy.deepcopy(packet['payload']))
        return SimpleNamespace(status_code=200,json=lambda:{'choices':[{'message':{'content':'Policy fixture complete.'}}]}),'api_key','guarded policy provider'
    runtime.perform_model_http_request=provider_policy
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=True
    check('real worker builds policy request',input_turn('Check policy placement without desktop input.'))
    contents=[str(row['content']) for row in sent[-1]['messages']]
    joined='\n'.join(contents)
    check('prefix included once and excluded absent',joined.count('POLICY_PREFIX_SENTINEL')==1 and 'POLICY_EXCLUDED_SENTINEL' not in joined)
    prefix_index=next(i for i,text in enumerate(contents) if 'POLICY_PREFIX_SENTINEL' in text)
    middle_index=next(i for i,text in enumerate(contents) if 'POLICY_MIDDLE_SENTINEL' in text)
    tail_index=next(i for i,text in enumerate(contents) if 'POLICY_TAIL_SENTINEL' in text)
    check('prefix and tail placement preserve original role',prefix_index<middle_index<tail_index and sent[-1]['messages'][prefix_index]['role']=='user')
    check('accounting retains promoted message identity',any(r['message_id']=='policy_old' and r['component']=='history_prefix' for r in runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']['assembled']['rows']))
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=False
    operator('CANCEL_ACTIVE_WORK()')
    store[:]=[item('immune','stay',context_policy={'decay_minutes':-1}),item('expired','go',context_policy={'decay_minutes':0}),item('ordinary','keep inherited')]
    runtime.update_chat_history('user','append checks expiry')
    check('expiry override works even with legacy global decay disabled',any(r.get('message_id')=='immune' for r in store) and not any(r.get('message_id')=='expired' for r in store) and any(r.get('message_id')=='ordinary' for r in store))
    check('delete protection applies through real receipt',policy('immune',{'protect_delete':True})['success'])
    before=copy.deepcopy(store)
    failed=operator('DELETE_MSG(2026-11-01 12:00:00)')
    check('blocked explicit deletion preserves selected messages',not failed['success'] and [r for r in store if r.get('message_id') in {'immune','ordinary'}]==[r for r in before if r.get('message_id') in {'immune','ordinary'}])
    store[:]=[item('compaction_keep','protected',context_policy={'protect_compaction':True}),item('compaction_drop','ordinary')]
    from aurora_compaction_targets import prepare_target
    from aurora_summary_runtime import workspace
    _,manifest=prepare_target(runtime,workspace(runtime),store,{})
    check('compaction uses same protection authority',manifest['replaceable_ids']==['compaction_drop'])
    images=[]
    for n in range(3):
        entry=item('img'+str(n),'');entry['timestamp']='2026-11-01 12:00:0'+str(n)
        entry['content']={'type':'image','data':'image'+str(n),'detail':'low','sticky':n==1}
        if n==0:entry['context_policy']={'protect_eviction':True}
        images.append(entry)
    store[:]=images;runtime.MAX_IMAGES_IN_HISTORY=2
    runtime.manage_image_history('image2')
    check('protected image survives while legacy sticky is evictable',[r['message_id'] for r in store]==['img0','img2'])
    check('legacy mode restored without erasing overrides',operator('SET_MESSAGE_POLICY_MODE(legacy)')['success'] and store[0]['context_policy']=={'protect_eviction':True})
    runtime.manage_image_history('image3',image_timestamp='2026-11-01 12:00:04')
    check('legacy image cap behavior restored',not any(r.get('message_id')=='img0' for r in store))
    store.clear()
    runtime.SEND_TO_MODEL=False
'''


def run_smoke():
    marker='    check("native/network guards never fired", not Path("forbidden-native-input.txt").exists())'
    fixture=continuation.SCENARIOS.replace(marker,SCENARIOS+'\n'+marker)
    continuation.harness.FIXTURE=continuation.CONTRACT_IMPORT_GUARD+continuation.CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+fixture
    return continuation.harness.run_smoke()


if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
