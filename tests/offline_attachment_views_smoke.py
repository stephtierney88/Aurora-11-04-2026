"""Guarded attachment preview/application and actual request material; no live provider."""
import json
import offline_continuation_smoke as continuation

SCENARIOS=r'''
    import copy
    import aurora_execution_evidence as evidence
    from aurora_summary_context import encode_command
    from aurora_summary_runtime import workspace,attached_messages,execute as execute_summary
    runtime.RUNTIME_SETTING_LOCKS['execution']=False
    runtime.RUNTIME_SETTING_LOCKS['live']=False
    store=workspace(runtime);record=store.create('PRIVATE_BODY_115 '+('irrelevant older detail '*70),'Attachment fixture',description='Small navigation hint')
    original=store.read(record['id']);version=store.snapshot()['version']
    def effect(op,**options):return operator(encode_command('CONTEXT_SOURCE',op=op,**options))['history_command_results'][0]
    opts=dict(source_id=record['id'],destination='pinned',mode='pointer')
    p=effect('preview_attachment',**opts)
    check('attachment preview arrives through actual command worker',p['success'] and p['effect_status']=='observed')
    check('preview is nonmutating and pointer omits body',store.snapshot()['version']==version and 'PRIVATE_BODY_115' not in p['text'])
    command=encode_command('CONTEXT_SOURCE',op='preview_attachment',**opts)
    denied=execute_summary(runtime,'CONTEXT_SOURCE',[command.split('(',1)[1][:-1]],False)
    check('model cannot choose attachment material',not denied['success'] and 'operator' in denied['reason'].lower())
    preview=p['attachment_preview'];apply=dict(**opts,**{k:preview[k] for k in ('expected_version','source_digest','preview_hash')})
    runtime.RUNTIME_SETTING_LOCKS['execution']=True
    check('locked execution blocks attachment publication',not effect('apply_attachment',**apply)['success'] and store.snapshot()['version']==version)
    runtime.RUNTIME_SETTING_LOCKS['execution']=False
    generation=runtime.MODEL_WORK.current().generation
    applied=effect('apply_attachment',**apply)
    check('explicit apply publishes expected workspace version',applied['success'] and store.snapshot()['version']==preview['after_version'])
    check('attachment change invalidates outstanding inference',runtime.MODEL_WORK.current().generation>generation)
    check('repeat stale preview refuses without replay',not effect('apply_attachment',**apply)['success'])
    check('original and source count preserved',store.read(record['id'])==original and len(store.snapshot()['records'])==1)
    packets=[]
    def measured_provider(packet,token):
        token.check();evidence.instrumented();evidence.attempt(packet['payload'],'chat_completions','api_key');packets.append(copy.deepcopy(packet['payload']))
        body=dict(model='fixture-provider',usage={'prompt_tokens':123,'completion_tokens':5,'total_tokens':128},choices=[{'message':{'content':'Fixture finished. No desktop action.'}}])
        evidence.response(status=200,body=body)
        return SimpleNamespace(status_code=200,json=lambda:body),'api_key','guarded fixture'
    runtime.perform_model_http_request=measured_provider
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=True
    runtime.MODEL_TRANSPORT='chat_completions'
    while not runtime.get_input_queue_store().empty():runtime.get_input_queue_store().get_nowait()
    operator('SET_CONTEXT_ACCOUNTING(request)')
    check('production worker performs measured attachment turn',input_turn('Inspect the attached navigation hint without taking actions.'))
    attached=[m for m in packets[-1]['messages'] if isinstance(m.get('content'),str) and m['content'].startswith('Explicit pinned source:')]
    check('actual request carries pointer not original body',len(attached)==1 and 'PRIVATE_BODY_115' not in attached[0]['content'] and record['id'] in attached[0]['content'])
    latest=runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest'];rows=latest['wire']['rows']
    row=next(r for r in rows if r['source_id']==record['id'])
    check('actual request accounting exposes view and original digest',row['attachment_mode']=='pointer' and row['source_digest']==record['digest'] and bool(row['attachment_text_digest']))
    runtime.SEND_TO_MODEL=False
    e=effect('preview_attachment',source_id=record['id'],destination='handoff',mode='excerpt',offset=0,length=16)
    p=e['attachment_preview'];a=effect('apply_attachment',**p['selector'],**{k:p[k] for k in ('expected_version','source_digest','preview_hash')})
    check('excerpt route replaces prior destination exactly',a['success'] and len(store.attachments())==1 and store.attachments()[0][0]=='handoff' and store.attachments()[0][1]['text'].endswith(original['text'][:16]))
    effect('attach',source_id=record['id'],destination='pinned',expected_version=store.snapshot()['version'])
    check('legacy attach restores full text',store.attachments()[0][1]['text']==original['text'] and 'attachment_view' not in store.attachments()[0][1])
    p=effect('preview_attachment',source_id=record['id'],destination='reference',mode='pointer')['attachment_preview']
    effect('apply_attachment',**p['selector'],**{k:p[k] for k in ('expected_version','source_digest','preview_hash')})
    check('reference destination removes injection but retains source',not attached_messages(runtime) and store.read(record['id'])==original)
'''


def run_smoke():
    marker='    check("native/network guards never fired", not Path("forbidden-native-input.txt").exists())'
    fixture=continuation.SCENARIOS.replace(marker,SCENARIOS+'\n'+marker)
    continuation.harness.FIXTURE=continuation.CONTRACT_IMPORT_GUARD+continuation.CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+fixture
    return continuation.harness.run_smoke()


if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
