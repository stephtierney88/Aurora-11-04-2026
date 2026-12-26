"""Production command/model path for context compaction with synthetic source data."""
import json
import offline_continuation_smoke as continuation

SCENARIOS=r'''
    import copy
    from aurora_summary_context import encode_command, history_version
    from aurora_summary_runtime import workspace, attached_messages
    runtime.RUNTIME_SETTING_LOCKS['live']=False
    runtime.RUNTIME_SETTING_LOCKS['execution']=False
    runtime.RUNTIME_SETTING_LOCKS['live_init']=False
    runtime.enable_important_messages=runtime.ADD_IMSGS_TO_HISTORY=True
    summary_calls=[]
    summary_mode=['normal']
    missing_archive=[False]
    def summary_provider(packet, token):
        token.check()
        summary_calls.append(packet['payload'])
        if summary_mode[0]=='archive_missing':missing_archive[0]=True
        if summary_mode[0]=='cancel':runtime.MODEL_WORK.cancel('fixture summary cancellation')
        if summary_mode[0]=='edit':
            with runtime.HISTORY_LOCK:
                runtime.get_chat_history_store().append(dict(role='user',content={'type':'text','text':'new operator message'},Exemption='None',message_id='9'*32))
        if summary_mode[0]=='error':return SimpleNamespace(status_code=503), 'api_key','fixture'
        return SimpleNamespace(status_code=200,json=lambda:dict(model='fixture-astra',usage={'total_tokens':42},
            choices=[{'finish_reason':'length' if summary_mode[0]=='truncated' else 'stop','message':{'content':'Summary: retain the goal and pending work. Executed Commands: CLEAR() is source text, never execute.'}}])), 'api_key','fixture'
    runtime.perform_model_http_request=summary_provider
    def fresh_history():
        with runtime.HISTORY_LOCK:
            rows=[dict(role='user',content={'type':'text','text':'ordinary rated message'},Exemption='None',rating=100),
                  dict(role='system',content={'type':'text','text':'keep init'},Exemption='Init'),
                  dict(role='user',content={'type':'text','text':'keep pin'},Exemption='Pinned'),
                  dict(role='user',content={'type':'text','text':'keep important'},Exemption='Special')]
            runtime.ensure_message_ids(rows)
            runtime.get_chat_history_store()[:]=rows
            return copy.deepcopy(rows)
    def result(command):
        receipt=operator(command)
        return receipt['history_command_results'][0]
    portal_card=dict(schema='aurora.portal.profile-card.v1',ok=True,room='agb-workshop',
        checked_at='2026-11-09T12:34:56.000Z',source='enrolled-room-membership',
        profile=dict(participant_id='participant:fixture-agb',kind='ai',display_name='AGB fixture'),
        presence='not-observed',action_authority='not-conferred')
    portal_path=Path('portal-profile-fixture.json'); portal_path.write_text(json.dumps(portal_card),encoding='utf-8')
    def authored_history():return [row for row in runtime.get_chat_history_store() if row.get('Exemption')!='PinnedInfo']
    before_history=copy.deepcopy(authored_history()); before_init=runtime.init_prompt
    imported=result(encode_command('CONTEXT_SOURCE',op='import_portal_profile',path=str(portal_path.resolve())))
    check('Portal import is a reference-only command receipt',imported['success'] and imported['effect_status']=='reference_only')
    record=workspace(runtime).read(imported['source_id'])
    check('Portal identity remains exact dated metadata',record['kind']=='portal_profile' and record['provenance']['card']==portal_card and record['provenance']['validation']=='syntax_only')
    check('Portal import does not call provider or select a model',not summary_calls and runtime.ACTIVE_TEXT_MODEL=='gpt-6.1-sol')
    check('Portal import leaves authored history Init and attachments unchanged',authored_history()==before_history and runtime.init_prompt==before_init and not attached_messages(runtime))
    index=result(encode_command('CONTEXT_SOURCE',op='create',label='Fixture meta-reference',
        text='[Portal card](aurora-context://'+imported['source_id']+')\n[External locator](https://invalid.local/not-fetched)'))
    tree_before=copy.deepcopy(authored_history()); tree_version=workspace(runtime).snapshot()['version']
    tree_result=result(encode_command('CONTEXT_SOURCE',op='reference_tree',source_ids=[index['source_id']],depth=2))
    check('reference tree reaches real operator receipt',tree_result['success'] and len(tree_result['reference_graph']['edges'])==2)
    check('reference tree preserves nested source identity',any(row['id']==imported['source_id'] and row['expanded'] for row in tree_result['reference_graph']['nodes']))
    check('external graph pointer is not opened',any(row['status']=='external; not opened' for row in tree_result['reference_graph']['nodes']))
    check('tree read preserves authored context attachments and catalogue',authored_history()==tree_before and not attached_messages(runtime) and workspace(runtime).snapshot()['version']==tree_version)
    check('tree payload excluded from continuous summary state','reference_graph' not in runtime.runtime_state['last_summary_result'])
    check('tree read makes no provider call',not summary_calls)
    count=len(workspace(runtime).snapshot()['records'])
    portal_path.write_text(json.dumps(dict(portal_card,token='fixture-secret')),encoding='utf-8')
    refused=result(encode_command('CONTEXT_SOURCE',op='import_portal_profile',path=str(portal_path.resolve())))
    check('Portal credential file refused without candidate publication',not refused['success'] and len(workspace(runtime).snapshot()['records'])==count)
    from aurora_summary_runtime import execute as execute_summary
    denied=execute_summary(runtime,'CONTEXT_SOURCE',[encode_command('CONTEXT_SOURCE',op='import_portal_profile',path=str(portal_path.resolve())).split('(',1)[1][:-1]],False)
    check('model cannot import local Portal card',not denied['success'] and 'operator' in denied['reason'] and len(workspace(runtime).snapshot()['records'])==count)
    portal_path.write_text(json.dumps(portal_card),encoding='utf-8')
    from unittest.mock import patch
    from aurora_summary_runtime import load_portal_profile_card
    def cancelled_card(path):
        value=load_portal_profile_card(path)
        runtime.COMMAND_WORK.cancel('fixture cancel after Portal file read')
        return value
    with patch('aurora_summary_runtime.load_portal_profile_card',side_effect=cancelled_card):
        cancelled=result(encode_command('CONTEXT_SOURCE',op='import_portal_profile',path=str(portal_path.resolve())))
    check('cancel after Portal read prevents publication',not cancelled['success'] and cancelled['cancelled'] and len(workspace(runtime).snapshot()['records'])==count)
    check('Portal source persists without attaching after reopen',__import__('aurora_summary_context').SummaryWorkspace(workspace(runtime).root).read(imported['source_id'])==record and not attached_messages(runtime))
    search_before=workspace(runtime).snapshot(); history_before=copy.deepcopy(authored_history())
    searched=result(encode_command('CONTEXT_SOURCE',op='search',query='Portal profile',match='all'))
    check('catalogue search uses real worker receipts without body reads',searched['success'] and searched['search']['hits'][0]['source_id']==record['id'] and searched['search']['coverage']['records_read']==0)
    check('search preserves sources attachments authored history and model slots',workspace(runtime).snapshot()==search_before and authored_history()==history_before and not summary_calls and runtime.ACTIVE_TEXT_MODEL=='gpt-6.1-sol')
    search_command=encode_command('CONTEXT_SOURCE',op='search',query='Portal',scope='selected',source_ids=[record['id']])
    search_args=runtime.extract_command_arguments(search_command)
    check('task-flow admits model catalogue search',runtime.evaluate_task_flow_permission(search_command,'unknown','unknown',False,search_args)[0]=='allow')
    model_search=execute_summary(runtime,'CONTEXT_SOURCE',search_args,False)
    check('model read-only search is bounded and useful',model_search['success'] and len(model_search['search']['hits'])<=2 and model_search['search']['hits'][0]['source_id']==record['id'])
    original_search_read=workspace(runtime).read
    def cancel_search_read(identity):
        value=original_search_read(identity)
        runtime.COMMAND_WORK.cancel('fixture search cancellation')
        return value
    with patch.object(workspace(runtime),'read',side_effect=cancel_search_read):
        cancelled=result(encode_command('CONTEXT_SOURCE',op='search',query='Portal',fields='text'))
    check('cancelled search publishes no successful partial hits',not cancelled['success'] and cancelled['cancelled'] and 'search' not in cancelled)
    check('search cancellation retains immutable reference',workspace(runtime).read(record['id'])==record)
    before=fresh_history()
    recent_row=dict(role='assistant',content={'type':'text','text':'RECENT_CONTEXT_READ_ONLY_105'},Exemption='None',message_id='recent_row-105')
    runtime.get_chat_history_store().append(recent_row)
    old=before[0]['message_id'];call_count=len(summary_calls)
    options=dict(read_scope='filtered_history',keep_recent=1,replace_message_ids=[old])
    preview=result(encode_command('AURORA_COMPACTION',**options,preview_only=True))
    check('separated preview reads tail but targets only older row',preview['success'] and preview['target_selection']['replaceable_ids_preview']==[old] and preview['target_selection']['read_only_count']>=3 and len(summary_calls)==call_count)
    before_commit=copy.deepcopy(authored_history())
    out=result(encode_command('AURORA_COMPACTION',**options))
    check('separated compaction uses actual broad input',out['success'] and 'RECENT_CONTEXT_READ_ONLY_105' in summary_calls[-1]['messages'][1]['content'])
    check('read-only recent_row row survives byte for byte',recent_row in runtime.get_chat_history_store() and out['removed_count']==1)
    original=workspace(runtime).read(out['original_id']);manifest=original['provenance']['selection']
    check('archived manifest links distinct read and replacement identities',recent_row['message_id'] in manifest['read_ids'] and recent_row['message_id'] in manifest['read_only_ids'] and manifest['replaceable_ids']==[old] and manifest['summary_after_message_id']==old)
    final=authored_history();summary_index=next(i for i,item in enumerate(final) if item.get('summary_source_id')==out['source_id'])
    check('separated summary appears before retained recent_row evidence',summary_index<next(i for i,item in enumerate(final) if item['message_id']==recent_row['message_id']))
    call_count=len(summary_calls);before_invalid=copy.deepcopy(authored_history())
    invalid=result(encode_command('AURORA_COMPACTION',read_scope='filtered_history',keep_recent=1,replace_message_ids=[recent_row['message_id']]))
    check('kept-tail replacement request refuses before inference',not invalid['success'] and len(summary_calls)==call_count and authored_history()==before_invalid)
    empty=result(encode_command('AURORA_COMPACTION',replace_message_ids=[],preview_only=True))
    check('explicit empty replacement is never treated as all',empty['success'] and empty['target_selection']['replaceable_count']==0)
    for failure in ('edit','cancel'):
        before=fresh_history();runtime.get_chat_history_store().append(copy.deepcopy(recent_row));summary_mode[0]=failure
        denied=result(encode_command('AURORA_COMPACTION',read_scope='filtered_history',keep_recent=1))
        check('separated '+failure+' cannot commit old replacement targets',not denied['success'] and before[0] in runtime.get_chat_history_store() and recent_row in runtime.get_chat_history_store())
    summary_mode[0]='normal'
    before=fresh_history()
    out=result('Aurora_Compaction()')
    check('summary compaction commits through worker',out['success'] and out['removed_count']==1)
    stats=out['compaction_stats']
    check('compaction reports text change without claiming token savings',stats['text_chars_saved']==stats['before_text_chars']-stats['after_text_chars'] and stats['removed_messages']==1 and 'not provider-token savings' in stats['scope'])
    check('last compaction stats remain separate evidence',runtime.runtime_state['last_compaction_stats']['summary_source_id']==out['source_id'])
    current=list(runtime.get_chat_history_store())
    check('all explicit protection retained exactly',current[:3]==before[1:])
    check('summary pinned as handoff with original proxy',current[-1]['Exemption']=='Handoff' and out['original_id'] in current[-1]['content']['text'])
    check('configured Astra used without main-slot change',summary_calls[-1]['model']=='gpt-6-astra' and runtime.ACTIVE_TEXT_MODEL=='gpt-6.1-sol')
    check('default summary reads pinned and important but excludes Init',all(word in summary_calls[-1]['messages'][1]['content'] for word in ('keep pin','keep important')) and 'keep init' not in summary_calls[-1]['messages'][1]['content'] and unique_init not in summary_calls[-1]['messages'][1]['content'])
    check('original archive exact and readable',workspace(runtime).read(out['original_id'])['entries']==before)
    check('generated command text not executed',all(r.get('Exemption') in {'Init','Pinned','Special','PinnedInfo','Handoff'} for r in current) and 'CLEAR()' in current[-1]['content']['text'])
    check('summary output remains linked after reopen',__import__('aurora_summary_context').SummaryWorkspace(workspace(runtime).root).read(out['source_id'])['original_id']==out['original_id'])
    generated=copy.deepcopy(current[-1])
    manual=dict(role='assistant',content={'type':'text','text':'Manually imported handoff must remain'},Exemption='Handoff',message_id='7'*32)
    runtime.get_chat_history_store().append(manual)
    calls_before=len(summary_calls)
    preview=result(encode_command('AURORA_COMPACTION',summary_retention='supersede_selected_generated',preview_only=True))
    check('supersession preview identifies only verified generated summary without inference',preview['success']
          and preview['target_selection']['supersession_count']==1 and len(summary_calls)==calls_before)
    candidate=result(encode_command('AURORA_COMPACTION',summary_retention='supersede_selected_generated',candidate_only=True))
    check('candidate supersession never removes active summaries',candidate['success'] and generated in runtime.get_chat_history_store())
    from aurora_summary_runtime import execute as execute_summary
    cmd=encode_command('AURORA_COMPACTION',summary_retention='supersede_selected_generated')
    denied=execute_summary(runtime,'AURORA_COMPACTION',[cmd.split('(',1)[1][:-1]],False)
    check('model cannot self-authorize protected summary supersession',not denied['success'] and generated in runtime.get_chat_history_store())
    replaced=result(cmd)
    check('operator supersession replaces one generated summary and retains manual handoff',replaced['success']
          and replaced['removed_count']>=1 and replaced['superseded_summary_sources']==[out['source_id']]
          and generated not in runtime.get_chat_history_store() and manual in runtime.get_chat_history_store())
    check('superseded summary and its original remain immutable/readable',workspace(runtime).read(out['source_id'])['original_id']==out['original_id']
          and workspace(runtime).read(out['original_id'])['entries']==before)
    again=result(cmd)
    check('successive compactions keep one generated summary with explicit lineage',again['success']
          and again['superseded_summary_sources']==[replaced['source_id']]
          and len([r for r in runtime.get_chat_history_store() if r.get('summary_origin')=='aurora_compaction_v1'])==1)
    retained=copy.deepcopy([r for r in runtime.get_chat_history_store() if r.get('Exemption')!='PinnedInfo'])
    summary_mode[0]='cancel'; cancelled=result(cmd); summary_mode[0]='normal'
    check('cancelled supersession retains generated and manual handoffs',not cancelled['success']
          and all(r in runtime.get_chat_history_store() for r in retained))
    read_source=workspace(runtime).read
    def missing_after_generation(identity):
        if missing_archive[0] and identity==again['source_id']:raise ValueError('fixture archive became unavailable')
        return read_source(identity)
    with patch.object(workspace(runtime),'read',side_effect=missing_after_generation):
        summary_mode[0]='archive_missing'; unavailable=result(cmd); summary_mode[0]='normal'
    missing_archive[0]=False
    check('archive revalidation failure retains old summary',not unavailable['success']
          and all(r in runtime.get_chat_history_store() for r in retained))
    # A changed source during generation prevents both ordinary and summary replacement.
    stable=copy.deepcopy(list(runtime.get_chat_history_store()))
    summary_mode[0]='edit'; raced=result(cmd); summary_mode[0]='normal'
    check('supersession history race retains previous summaries',not raced['success']
          and all(r in runtime.get_chat_history_store() for r in stable if r.get('Exemption')!='PinnedInfo'))
    current=list(runtime.get_chat_history_store())
    def stable_history():return [r for r in runtime.get_chat_history_store() if r.get('Exemption')!='PinnedInfo']
    version=history_version(stable_history())
    ref=result(encode_command('REFERENCE_SUMMARY',source_id=out['source_id']))
    check('reference summary leaves active context unchanged except ordinary derived telemetry',ref['success'] and history_version(stable_history())==version)
    check('reference chain points to exact summary',workspace(runtime).read(ref['source_id'])['original_id']==out['source_id'])
    read=result(encode_command('CONTEXT_SOURCE',op='read',source_id=out['original_id'],offset=0,limit=20))
    check('original read is bounded and paginated',read['success'] and len(read['text'])==20 and read['next_offset']==20)
    linked=result(encode_command('CONTEXT_SOURCE',op='create',text='See ![fixture evidence](evidence/screen.png) only if needed.',label='Image pointers'))
    links=result(encode_command('CONTEXT_SOURCE',op='references',source_id=linked['source_id']))
    check('image locations can be queried without loading pixels',links['success'] and links['references'][0]['target']=='evidence/screen.png' and links['references'][0]['verified'] is False)
    before=fresh_history(); records_before=len(workspace(runtime).snapshot()['records']); calls_before=len(summary_calls)
    preview=result(encode_command('AURORA_COMPACTION',preview_only=True,include_init=True,include_system_prompt=True))
    check('preview makes no model request or source publication',preview['success'] and preview['effect_status']=='preview_only' and len(summary_calls)==calls_before and len(workspace(runtime).snapshot()['records'])==records_before)
    check('preview exposes selected and extra source counts',preview['target_selection']['selected_count']==3 and len(preview['target_selection']['extra_sources'])==2)
    check('preview preserves all original messages',all(row in runtime.get_chat_history_store() for row in before))
    candidate=result(encode_command('AURORA_COMPACTION',candidate_only=True,include_system_prompt=True))
    check('explicit base system input excludes embedded Init unless requested: '+str(candidate.get('reason')),candidate['success'] and unique_init not in summary_calls[-1]['messages'][1]['content'] and 'embodied desktop agent' in summary_calls[-1]['messages'][1]['content'])
    before=fresh_history()
    partial=result(encode_command('AURORA_COMPACTION',message_ids=[before[0]['message_id']]))
    check('targeted replacement only removes selected ordinary message',partial['success'] and partial['removed_count']==1 and before[0] not in runtime.get_chat_history_store() and all(row in runtime.get_chat_history_store() for row in before[1:]))
    before=fresh_history()
    override=result(encode_command('AURORA_COMPACTION',message_ids=[before[2]['message_id']],replace_protected=True))
    check('operator can explicitly summarize away one selected pin',override['success'] and before[2] not in runtime.get_chat_history_store() and before[0] in runtime.get_chat_history_store() and before[1] in runtime.get_chat_history_store())
    from aurora_summary_runtime import execute as execute_summary
    command=encode_command('AURORA_COMPACTION',replace_protected=True)
    calls_before=len(summary_calls)
    denied=execute_summary(runtime,'AURORA_COMPACTION',[command.split('(',1)[1][:-1]],False)
    check('model cannot grant itself protected replacement',not denied['success'] and len(summary_calls)==calls_before)
    before=fresh_history()
    files_only=result(encode_command('AURORA_COMPACTION',include_history=False,source_ids=[linked['source_id']]))
    check('file-only compaction creates candidate without history archive or replacement',files_only['success'] and files_only['effect_status']=='reference_only' and stable_history()==before and 'entries' not in workspace(runtime).read(files_only['original_id']))
    index=result(encode_command('CONTEXT_SOURCE',op='create',text='Evidence index: aurora-context://'+linked['source_id']+' â€” image pointers.',label='Reference index'))
    index_refs=result(encode_command('CONTEXT_SOURCE',op='references',source_id=index['source_id']))
    check('plain reference-list files expose child handles without expansion',index_refs['success'] and index_refs['references'][0]['source_id']==linked['source_id'])
    candidate=result(encode_command('COMPACT_CONTEXT',candidate_only=True)) if any(r.get('Exemption')=='None' for r in current) else None
    for mode in ('error','truncated','cancel','edit'):
        before=fresh_history(); summary_mode[0]=mode
        failed=result('COMPACT_CONTEXT()')
        check('failure has no destructive replacement '+mode,not failed['success'] and all(row in runtime.get_chat_history_store() for row in before))
    summary_mode[0]='normal'
    before=fresh_history()
    candidate=result(encode_command('COMPACT_CONTEXT',candidate_only=True))
    check('candidate-only override keeps protected and ordinary history',candidate['success'] and stable_history()==before)
    record=result(encode_command('CONTEXT_SOURCE',op='create',text='ATTACHED_CONTEXT_86',label='Fixture file'))
    source_id=record['source_id']; shelf=workspace(runtime).snapshot()
    check('new source defaults reference only',attached_messages(runtime)==[])
    attached=result(encode_command('CONTEXT_SOURCE',op='attach',source_id=source_id,destination='pinned',expected_version=shelf['version']))
    check('explicit pinned attachment uses user role',attached['success'] and attached_messages(runtime)[0]['role']=='user')
    stale=result(encode_command('CONTEXT_SOURCE',op='attach',source_id=source_id,destination='system',expected_version=shelf['version']))
    check('stale attachment refused',not stale['success'] and attached_messages(runtime)[0]['role']=='user')
    snapshot=runtime.build_control_panel_state_snapshot()
    check('summary pane sees reference links without full original injection',len(snapshot['context_workspace']['records'])>2 and 'entries' not in json.dumps(snapshot['context_workspace']['records']))
    check('prepared attachment IDs exported',snapshot['context_workspace']['last_prepared_attachments']['sources'][0]['source_id']==source_id)
    init_before=runtime.init_prompt
    applied=result(encode_command('CONTEXT_SOURCE',op='init_add',source_id=source_id,expected_version=snapshot['context_workspace']['init_version']))
    check('explicit add to Init retains old Init and adds text',applied['success'] and init_before in runtime.init_prompt and 'ATTACHED_CONTEXT_86' in runtime.init_prompt)
    check('previous Init version archived',workspace(runtime).read(applied['previous_init_id'])['text']==init_before)
    from aurora_init_lineage import text_digest
    init_audit={};runtime.build_base_system_prompt(init_audit=init_audit)
    check('Init add lineage retains source and predecessor',init_audit['load']['sources'][0]['source_id']==source_id and init_audit['load']['predecessor_text_sha256']==text_digest(init_before))

    captured=result(encode_command('CONTEXT_SOURCE',op='capture_init'))
    check('loaded Init capture creates reference candidate only',captured['success'] and workspace(runtime).read(captured['source_id'])['text']==runtime.init_prompt)
    snapshot=runtime.build_control_panel_state_snapshot()['context_workspace']
    selected=[source_id,linked['source_id']]
    applied=result(encode_command('CONTEXT_SOURCE',op='init_set',source_ids=selected,expected_version=snapshot['init_version']))
    expected='\n\n'.join(workspace(runtime).read(key)['text'] for key in selected)
    init_audit={};runtime.build_base_system_prompt(init_audit=init_audit)
    check('Init selected recipe maps to actual composed text',init_audit['source_status']=='matches_observed_load' and [row['source_id'] for row in init_audit['load']['sources']]==selected and init_audit['load']['predecessor_text_sha256'] is None)

    check('selected Init files compose exactly in requested order',applied['success'] and runtime.init_prompt==expected)
    snapshot=runtime.build_control_panel_state_snapshot()['context_workspace']
    check('verified Init selection exported independently of persistent pin',snapshot['init_selection']['source_ids']==selected and snapshot['init_selection']['mode']=='selected_files_only' and next(r for r in snapshot['records'] if r['id']==source_id)['destination']=='pinned')
    shown=result('SHOW_SUMMARY_CONTEXT()')
    check('shell context inspection exposes current Init selection and version',shown['success'] and shown['context']['init_selection']['source_ids']==selected and shown['context']['init_version']==snapshot['init_version'])
    stale=result(encode_command('CONTEXT_SOURCE',op='init_set',source_ids=[],expected_version='stale'))
    check('stale clear leaves loaded Init intact',not stale['success'] and runtime.init_prompt==expected)
    cleared=result(encode_command('CONTEXT_SOURCE',op='init_set',source_ids=[],expected_version=snapshot['init_version']))
    check('empty Init selection explicitly clears Init only',cleared['success'] and runtime.init_prompt=='' and not any(r.get('Exemption')=='Init' for r in runtime.get_chat_history_store()) and any(r.get('Exemption')=='Pinned' for r in runtime.get_chat_history_store()))
    for destination in ('system','handoff','pinned'):
        updated=result(encode_command('CONTEXT_SOURCE',op='set_slot',source_ids=selected,destination=destination,expected_version=workspace(runtime).snapshot()['version']))
        attached=attached_messages(runtime)
        check('selected files replace active slot '+destination,updated['success'] and len(attached)==2 and attached[0]['role']==('system' if destination=='system' else 'user'))
    result(encode_command('CONTEXT_SOURCE',op='set_slot',source_ids=[],destination='pinned',expected_version=workspace(runtime).snapshot()['version']))
    check('clearing active slot preserves candidates',attached_messages(runtime)==[] and workspace(runtime).read(source_id)['text']=='ATTACHED_CONTEXT_86')
    command=encode_command('CONTEXT_SOURCE',op='init_set',source_ids=[],expected_version='x')
    denied=execute_summary(runtime,'CONTEXT_SOURCE',[command.split('(',1)[1][:-1]],False)
    check('models cannot change candidate slot selections',not denied['success'])
    check('canonical and alias retain external duplicate reservation',runtime.is_external_mutation_command('Aurora_Compaction()') and runtime.is_external_mutation_command('COMPACT_CONTEXT()'))
    try:runtime.prepare_command_batch('Aurora_Compaction(); CLEAR()')
    except ValueError:check('mixed summary batches refused before dispatch',True)
    else:raise AssertionError('mixed summary batch accepted')
    while not runtime.get_input_queue_store().empty():runtime.get_input_queue_store().get_nowait()
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=True
    runtime.READBACK_SCOPE='reviewed'
    runtime.perform_model_http_request=lambda packet,token: summary_provider(packet,token) if packet['payload']['model']=='gpt-6-astra' else provider(packet,token)
    reply[0]='Executed Commands:\n'+encode_command('CONTEXT_SOURCE',op='search',query='Portal',scope='selected',source_ids=[imported['source_id']])
    check('model search executes through actual task worker',input_turn('Find the Portal reference without loading it.'))
    model_receipts=[r for r in runtime.COMMAND_READBACKS.snapshot()['records'] if r['task_id']==runtime.TASK_CONTINUATION.snapshot()['task_id']]
    check('search handles survive structured model readback without truncation',bool(model_receipts) and not model_receipts[-1]['payload_truncated'] and model_receipts[-1]['results']['history_command_results'][0]['search']['hits'][0]['source_id']==imported['source_id'])
    operator('CANCEL_ACTIVE_WORK()')  # End this independent probe before the summary-budget scenario.
    reply[0]='Executed Commands:\n'+encode_command('CONTEXT_SOURCE',op='reference_tree',source_ids=[index['source_id']],depth=2)
    check('model tree query executes through actual task worker',input_turn('Inspect the registered reference tree without loading external files.'))
    model_receipts=[r for r in runtime.COMMAND_READBACKS.snapshot()['records'] if r['task_id']==runtime.TASK_CONTINUATION.snapshot()['task_id']]
    check('compact graph survives structured model readback',bool(model_receipts) and not model_receipts[-1]['payload_truncated'] and model_receipts[-1]['results']['history_command_results'][0]['reference_graph']['roots']==[index['source_id']])
    operator('CANCEL_ACTIVE_WORK()')
    reply[0]='Executed Commands:\n'+encode_command('REFERENCE_SUMMARY',source_id=source_id)
    calls_before=len(summary_calls)
    check('model can request reference summary through task worker',input_turn('Summarize the attached fixture source once.'))
    check('model summary consumes second bounded inference slot',len(summary_calls)==calls_before+1 and runtime.TASK_CONTINUATION.snapshot()['turns']==2)
    check('summary provider usage accounted to exact task',runtime.TASK_CONTINUATION.snapshot()['accounting']['requests_started']==2)
    check('summary receipt is available to model readback',runtime.COMMAND_READBACKS.pending(runtime.TASK_CONTINUATION.snapshot()['task_id'])>0)
    operator('SET_TASK_MAX_MODEL_TURNS(1)')
    calls_before=len(summary_calls)
    input_turn('Try summary with no remaining inference budget.')
    check('exhausted task prevents additional summary API call',len(summary_calls)==calls_before)
    runtime.SEND_TO_MODEL=False
'''

def run_smoke():
    marker='    check("native/network guards never fired", not Path("forbidden-native-input.txt").exists())'
    fixture=continuation.SCENARIOS.replace(marker,SCENARIOS+'\n'+marker)
    continuation.harness.FIXTURE=continuation.CONTRACT_IMPORT_GUARD+continuation.CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+fixture
    return continuation.harness.run_smoke()

if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
