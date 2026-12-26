"""Actual Memory handlers/inbox/receipts with synthetic sources and no live effects."""
import hashlib
import json
import time
from pathlib import Path

ALPHA = ('Alpha evidence ' + 'preserve the original constraint; ' * 24).strip()
BETA = 'Beta different source, never a fallback for Alpha.'

SEED = r'''
import json
import os
runtime.pyautogui.position = lambda: SimpleNamespace(x=0,y=0)
runtime.display_message = lambda *a,**kw: None
runtime.maybe_run_game_focus_recovery = lambda *a,**kw: None
runtime.EPISODIC_MEMORY_PERIODIC_TRIGGER_ENABLED = False
runtime.EPISODIC_MEMORY_SCENE_TRIGGER_ENABLED = False
runtime.EPISODIC_MEMORY_EMBEDDINGS_MODE = 'off'
original_execute = runtime.execute_command_entry
original_clock = runtime.RETRIEVAL_RESULTS.clock
def execute(entry):
    # Expire through the existing TTL clock, not by replacing production reads.
    if Path('expire-retained').exists():
        runtime.RETRIEVAL_RESULTS.clock = lambda: original_clock()+3600
    with Path('memory-dispatches.jsonl').open('a',encoding='utf-8') as f:
        f.write(json.dumps(entry)+'\n')
    result = original_execute(entry)
    p=Path('memory-observed.json'); tmp=p.with_suffix('.pending')
    tmp.write_text(json.dumps(dict(request_id=entry.get('request_id'),
        notes=list(runtime.agent_state.notes),episodic=runtime.build_episodic_memory_state_snapshot())),encoding='utf-8')
    os.replace(tmp,p)
    return result
runtime.execute_command_entry = execute
runtime.main()
'''


def seed_store(work):
    store=work/'aurora_memory'/'episodic_snapshots.jsonl'
    store.parent.mkdir(parents=True,exist_ok=True)
    rows=[dict(snapshot_id=name,timestamp='2026-11-13 00:00:00',created_at_epoch=1,
               summary_text=text,summary_hash=hashlib.sha256(text.encode()).hexdigest(),
               tags=[name],reason='owned offline cockpit seed')
          for name,text in [('Alpha',ALPHA),('Beta',BETA)]]
    store.write_text(''.join(json.dumps(row)+'\n' for row in rows),encoding='utf-8')


def check_memory_cockpit(app,work,pump,until,snapshot,receipt):
    import aurora2_control_panel as panel
    from aurora_control_plane import append_jsonl_record,control_plane_paths,journal_offsets,read_jsonl_from
    checks=[]; sent=[]; outcomes=[]
    paths=control_plane_paths(work)
    original_send=app.send_raw
    store=work/'aurora_memory'/'episodic_snapshots.jsonl'; original_bytes=store.read_bytes()
    def check(label,condition):
        if not condition:
            (work/'memory-progress.json').write_text(json.dumps(dict(checks=checks,outcomes=outcomes,failed=label),indent=2),encoding='utf-8')
            raise AssertionError(label)
        checks.append(label)
        (work/'memory-progress.json').write_text(json.dumps(dict(checks=checks,outcomes=outcomes),indent=2),encoding='utf-8')
    def send(command):
        record=original_send(command);sent.append((command,record));return record
    app.send_raw=send
    def observed():
        try:return json.loads((work/'memory-observed.json').read_text(encoding='utf-8'))
        except (FileNotFoundError,PermissionError,json.JSONDecodeError):return {}
    def action(handler,success=True):
        before=len(sent);handler()
        check('one explicit command '+str(before),len(sent)==before+1)
        command,record=sent[-1]; rid=record['request_id']
        until(lambda:receipt(rid) is not None,command,timeout=20)
        row=receipt(rid); results=row.get('retrieval_results') or []
        check('typed result '+str(before),len(results)==1 and results[0].get('success') is success)
        until(lambda:observed().get('request_id')==rid,'observed state '+str(before))
        outcomes.append(dict(command=command,request_id=rid,receipt=row))
        until(lambda:not getattr(app,'_episodic_receipt_clients',{}),'receipt feedback '+str(before))
        app.refresh_now();pump(.1)
        return results[0],row
    def preview(query,mode='retained'):
        app.episodic_query_var.set(query)
        app.episodic_search_vars['text_filter'].set(query)
        app.episodic_tags_required_var.set(query)
        app.episodic_search_vars['result_mode'].set(mode)
        app.episodic_backend_var.set('off')
        result,row=action(app.send_episodic_retrieval)
        until(lambda:app.state_cache.get('episodic_memory',{}).get('last_search_query')==query,'rendered '+query)
        return result,row
    app.show_tab('Episodic');pump()
    state=snapshot();check('offline lock remains',not state['modes']['live'] and state['locks']['live'])
    a,_=preview('Alpha');handle=a['search']['retained_result']['handle']
    app.use_displayed_retrieval_handle()
    check('Use displayed selects exact Alpha handle',app.episodic_result_handle_var.get()==handle)
    inspect,_=action(app.inspect_retained_retrieval)
    item=inspect['page']['items'][0]
    check('Inspect full original beyond display abbreviation',item['candidate']['record']['summary_text']==ALPHA)
    preview('Beta')
    check('different preview preserves selected Alpha',app.episodic_result_handle_var.get()==handle)
    app.episodic_promote_index_var.set(str(item['item_index']))
    app.episodic_promote_target_var.set('notes');app.episodic_promote_prefix_var.set('Exact')
    promoted,receipt_a=action(app.send_episodic_promotion)
    promotion_record=sent[-1][1]
    check('promotion uses Alpha despite Beta preview',promoted['snapshot_id']=='Alpha' and promoted['summary']=='Exact: '+ALPHA)
    check('promotion records source digests',promoted['record_sha256']==item['record_sha256'] and promoted['content_sha256']==inspect['page']['content_sha256'])
    notes=list(observed()['notes'])
    check('live notes match exact after evidence',notes==['Exact: '+ALPHA] and promoted['after']['count']==1 and promoted['before']['count']==0)
    offsets=journal_offsets(work);dispatch_before=(work/'memory-dispatches.jsonl').read_bytes()
    append_jsonl_record(paths['inbox'],promotion_record)
    until(lambda:any(r.get('event')=='mutation_duplicate_suppressed' and r.get('request_id')==promotion_record['request_id']
          for r in read_jsonl_from(paths['bridge_log'],offsets['bridge_log'])[0]),'duplicate suppression')
    duplicate=[None]
    def duplicate_ready():
        rows=read_jsonl_from(paths['command_log'],offsets['command_log'])[0]
        duplicate[0]=next((r for r in rows if r.get('event')=='command_result' and r.get('request_id')==promotion_record['request_id']),None)
        return duplicate[0] is not None
    until(duplicate_ready,'duplicate terminal receipt')
    check('duplicate identity and receipt preserved',duplicate[0]['mutation_admission_id']==receipt_a['mutation_admission_id'] and duplicate[0]['retrieval_results']==receipt_a['retrieval_results'])
    check('duplicate does not execute again',(work/'memory-dispatches.jsonl').read_bytes()==dispatch_before)
    empty,_=preview('NoSuchSyntheticSource')
    check('empty results explicit',empty['search']['returned_records']==0)
    app.use_displayed_retrieval_handle();empty_handle=app.episodic_result_handle_var.get()
    empty_page,_=action(app.inspect_retained_retrieval)
    check('empty handle inspects empty set',empty_page['page']['items']==[])
    failure,_=action(app.send_episodic_promotion,False)
    check('empty cannot promote Beta or Alpha',observed()['notes']==notes and failure['effect_status']=='not_applied')
    check('failure visible beside promotion','failed' in app.episodic_promotion_status_var.get().lower() or 'unconfirmed' in app.episodic_promotion_status_var.get().lower())
    preview('Beta','legacy');app.use_displayed_retrieval_handle()
    check('missing displayed handle preserves empty choice',app.episodic_result_handle_var.get()==empty_handle)
    app.episodic_result_handle_var.set('rr_'+'f'*32)
    missing,_=action(app.inspect_retained_retrieval,False)
    check('unknown handle explicit failure',missing['success'] is False and observed()['notes']==notes)
    app.episodic_result_handle_var.set(handle)
    (work/'expire-retained').write_text('owned TTL clock advancement',encoding='utf-8')
    expired,_=action(app.send_episodic_promotion,False)
    check('expired exact handle cannot fallback',expired['effect_status']=='not_applied' and observed()['notes']==notes and app.episodic_result_handle_var.get()==handle)
    app.episodic_result_handle_var.set('');app.episodic_promote_prefix_var.set('')
    legacy,_=action(app.send_episodic_promotion)
    check('explicit blank retains legacy Beta promotion',legacy['selection_mode']=='legacy_preview' and legacy['snapshot_id']=='Beta')
    count=len(sent)
    app.show_tab('Conversation');app.show_tab('Episodic');app.refresh_now();pump(.2)
    check('view navigation and refresh send nothing',len(sent)==count)
    check('original snapshot bytes preserved',store.read_bytes()==original_bytes)
    check('native and network guard intact',not (work/'forbidden-native-input.txt').exists())
    # Closing cancels only UI polling, never an admitted command. Reopen against
    # the same runtime; no automatic resend or restoration of an old selection.
    dispatches_before_close=(work/'memory-dispatches.jsonl').read_text(encoding='utf-8').splitlines()
    app.episodic_result_handle_var.set(handle)
    app.inspect_retained_retrieval();closing_request=sent[-1][1]['request_id']
    app.on_close()
    check('closing removes owned receipt callback',getattr(app,'_episodic_receipt_after',None) is None)
    reopened=panel.AuroraControlPanel();reopened.withdraw()
    errors=[];reopened.report_callback_exception=lambda k,v,t:errors.append(str(v))
    reopened.show_tab('Episodic')
    try:
        deadline=time.monotonic()+15
        while time.monotonic()<deadline:
            reopened.update();time.sleep(.03)
            if receipt(closing_request) and reopened.state_cache.get('episodic_memory',{}).get('last_promoted_snapshot_id')=='Beta':break
        check('reopened sees runtime promotion',reopened.state_cache.get('episodic_memory',{}).get('last_promoted_snapshot_id')=='Beta')
        check('close did not replay or erase command outcome',receipt(closing_request)['retrieval_results'][0]['success'] is False)
        check('reopen has no hidden selected old handle',reopened.episodic_result_handle_var.get()=='')
        check('reopen has no receipt callback error',not errors)
    finally:reopened.on_close()
    dispatches_after_close=(work/'memory-dispatches.jsonl').read_text(encoding='utf-8').splitlines()
    check('reopened observer sends no extra commands',len(dispatches_after_close)==len(dispatches_before_close)+1
          and json.loads(dispatches_after_close[-1])['request_id']==closing_request)
    check('reopen preserves original snapshot bytes',store.read_bytes()==original_bytes)
    return dict(checks=checks,outcomes=outcomes,original_sha256=hashlib.sha256(original_bytes).hexdigest())
