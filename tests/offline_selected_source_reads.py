"""Guarded real command-to-model readback; no provider or native desktop access."""
import json
import offline_navigation_lifecycle as baseline
import offline_responses_smoke as harness
from offline_runtime_smoke import CONTRACT_FIXTURE, CONTRACT_IMPORT_GUARD

SCENARIOS=r'''
import copy
import aurora_execution_evidence as evidence
from aurora_summary_runtime import workspace
from aurora_navigation_card import preview_workspace_navigation,preview_archive_navigation
from aurora_navigation_context import configuration_from_preview
from aurora_transcript_store import TranscriptStore
from aurora_transcript_archive import TranscriptArchive
from aurora_control_plane import append_bridge_request
from aurora_selected_source_commands import COMMAND
from aurora_command_contracts import reviewed_command_description

runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=True
runtime.RUNTIME_SETTING_LOCKS['execution']=runtime.RUNTIME_SETTING_LOCKS['live']=False
runtime.CONTEXT_ACCOUNTING_MODE='request'
runtime.TASK_CONTINUATION_MODE='bounded';runtime.TASK_MAX_MODEL_TURNS=20;runtime.TASK_MAX_SECONDS=300
runtime.READBACK_SCOPE='reviewed';runtime.READBACK_WAKE_ENABLED=True
runtime.COMMAND_DISCOVERY_CONTEXT=False
runtime.init_prompt=unique_init;runtime.INIT_DELIVERY_MODE='system_once'
packets=[]
original_provider=provider
def capture(packet,token):
    token.check()
    evidence.instrumented()
    evidence.attempt(packet['payload'],'chat_completions','api_key')
    packets.append(copy.deepcopy(packet['payload']))
    response,mode,source=original_provider(packet,token)
    evidence.response(status=response.status_code,body=response.json())
    return response,mode,source
runtime.perform_model_http_request=capture

def command(preview,source_id,start,end):
    return 'READ_SELECTED_SOURCE('+','.join([source_id,preview['source']['version'],str(start),str(end)])+')'

def model_read(text,sentinel):
    before=len(packets)
    reply[0]='Executed Commands:\n'+text
    check('model read request dispatched',bool(input_turn('Read only the selected saved evidence.')))
    receipt=recent[-1]
    check('model read succeeds with typed receipt',receipt['success'] and receipt['history_command_results'][0]['success'])
    task_id=runtime.TASK_CONTINUATION.snapshot()['task_id']
    rows=[r for r in runtime.COMMAND_READBACKS.snapshot()['records'] if r['task_id']==task_id and r['phase']=='pending']
    check('exact readback retained without payload truncation',len(rows)==1 and not rows[0]['payload_truncated'])
    reply[0]='Inspected selected reference data.'
    check('readback continuation wakes without screenshot',runtime.maybe_run_due_inference_turn());drain()
    body=packets[-1]
    manifests=[json.loads(m['content'].split('\n',1)[1]) for m in body['messages']
        if isinstance(m.get('content'),str) and m['content'].startswith('Command execution readbacks')]
    check('model receives one exact selected result',len(manifests)==1 and sentinel in json.dumps(manifests[0],ensure_ascii=False))
    check('read body not implicitly pinned or retained',not any(sentinel in str(row) for row in runtime.get_chat_history_store()))
    check('readback consumed once without idle loop',len(packets)==before+2 and not runtime.COMMAND_READBACKS.pending(task_id) and not runtime.maybe_run_due_inference_turn())
    ledger=runtime.CONTEXT_ACCOUNTING_LEDGER.snapshot()['latest']
    check('whole-request accounting observes readback wire',ledger['wire']['messages']==len(body['messages']))
    return receipt

proof={}
try:
    store=workspace(runtime);body='SELECTED_TEXT_EVIDENCE_154\n'+'UNREQUESTED_TAIL_154'
    source=store.create(body,'Selected text metadata');other=store.create('OTHER_BODY_154','Other metadata')
    preview=preview_workspace_navigation(store,[source['id']])
    text=command(preview,source['id'],0,len('SELECTED_TEXT_EVIDENCE_154'))
    check('new read setting defaults off',runtime.SELECTED_SOURCE_READS=='off')
    check('off read rejects without source delivery',not operator(text)['success'])
    check('operator enables selected reads',operator('SET_SELECTED_SOURCE_READS(selected)')['success'])
    check('operator selects exact navigation',operator('SET_NAVIGATION_CONTEXT('+configuration_from_preview(preview)+')')['success'])
    check('new command discoverable',COMMAND in runtime.command_dispatch and reviewed_command_description(COMMAND)['signature'].startswith(COMMAND))
    catalog=json.loads((runtime.AURORA_REFERENCE_ROOT/'commands'/'commands.json').read_text(encoding='utf-8'))
    check('generated catalogue describes read and setting', {COMMAND,'SET_SELECTED_SOURCE_READS'} <= {row['command'] for row in catalog['commands']})
    before=runtime.SELECTED_SOURCE_READS
    denied=runtime.execute_registered_setting_command('SET_SELECTED_SOURCE_READS',['off'],is_user=False)
    check('model cannot change read permission',not denied['success'] and runtime.SELECTED_SOURCE_READS==before)
    try:runtime.prepare_command_batch('SET_READBACK_SCOPE(discovery);'+text)
    except runtime.CommandSyntaxError:pass
    else:raise AssertionError('Read must be standalone before any batch effect')
    check('batch rejection preserves previous scope',runtime.READBACK_SCOPE=='reviewed')
    check('unselected source rejects',not operator(command(preview,other['id'],0,5))['success'])
    first=model_read(text,'SELECTED_TEXT_EVIDENCE_154')
    check('unrequested bodies absent from every packet',all('UNREQUESTED_TAIL_154' not in json.dumps(p) and 'OTHER_BODY_154' not in json.dumps(p) for p in packets))
    count=runtime.COMMAND_READBACKS.snapshot()['retained']
    runtime.ingest_command_result(first)
    check('duplicate command receipt never republishes content',runtime.COMMAND_READBACKS.snapshot()['retained']==count)
    store.create('new','Changed index');check('stale command fails without partial content',not operator(text)['success'])
    journal=TranscriptStore(Path.cwd()/'selected-read-transcript');journal.append('fixture','test',dict(text='SELECTED_EVENT_EVIDENCE_154'))
    archive=TranscriptArchive(journal.root);sid=archive.seal('fixture')['segment']['handle']['segment_id']
    archived=preview_archive_navigation(archive,'fixture',[sid])
    operator('SET_NAVIGATION_CONTEXT('+configuration_from_preview(archived)+')')
    model_read(command(archived,sid,1,1),'SELECTED_EVENT_EVIDENCE_154')
    check('operator restores off',operator('SET_SELECTED_SOURCE_READS(off)')['success'])
    check('off restoration rejects later reads',not operator(command(archived,sid,1,1))['success'])
    check('native guards unused',not Path('forbidden-native-input.txt').exists())
    proof=dict(status='passed',check_count=len(checks),checks=checks,fake_requests=len(packets),
        real_api_calls=0,native_calls=0,scope='Real guarded command/settings/receipt/request/accounting; fake provider, not task-quality or live acceptance.')
finally:
    runtime.SEND_TO_MODEL=runtime.ENABLE_MODEL_RESPONSES=False;runtime.set_agent_running(False)
    worker.join(2);assert not worker.is_alive();assert not runtime.MODEL_IO.busy
Path('proof.json').write_text(json.dumps(proof,indent=2),encoding='utf-8')
'''


def run_smoke():
    previous=harness.FIXTURE
    try:
        harness.FIXTURE=CONTRACT_IMPORT_GUARD+CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+baseline.SETUP+SCENARIOS
        return harness.run_smoke()
    finally:harness.FIXTURE=previous


if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
