"""Real Handoff command worker and request packing, with native/network guards."""
import json
import offline_continuation_smoke as continuation

SCENARIOS = continuation.SCENARIOS.split('proof = {}', 1)[0] + r'''
import copy
import hashlib
from unittest.mock import patch
from aurora_history_controls import read_handoff_source

def handoff(command):
    receipt = operator(command)
    assert receipt['history_command_results'], receipt
    return receipt, receipt['history_command_results'][0]

try:
    runtime.init_prompt = unique_init
    runtime.initiate_and_handoff()
    runtime.runtime_state['recent_feedback'] = ['HANDOFF_ROUNDTRIP_93: deliver the parcel; café / ポケモン.']
    path = Path(runtime.logging_folder) / 'handoff fixture 93.txt'
    saved = operator('SAVE_HANDOFF(handoff fixture 93.txt)')
    check('existing SAVE_HANDOFF succeeds through command worker', saved['success'] and path.exists())
    original = path.read_bytes()
    runtime.runtime_state['recent_feedback'] = []
    receipt, loaded = handoff('retrieve_handoff(handoff fixture 93.txt)')
    check('lowercase legacy binding loads typed history', loaded['success'] and loaded['added_count']==1)
    row = next(r for r in runtime.get_chat_history_store() if r.get('message_id') in loaded['added_message_ids'])
    check('exact source bytes and canonical identity recorded', row['Exemption']=='Handoff' and
          row['handoff_source']['sha256']==hashlib.sha256(original).hexdigest() and bool(row['timestamp_iso']))
    _, again = handoff('RETRIEVE_HANDOFF(handoff fixture 93.txt)')
    check('duplicate keeps original identity and skips invalidation', again['success'] and again['duplicate_suppressed']
          and again['duplicate_message_id']==row['message_id'] and not again['model_work_cancelled']
          and again['before_version']==again['after_version'])
    check('both load bindings retain external mutation reservation', runtime.is_external_mutation_command('RETRIEVE_HANDOFF()')
          and runtime.is_external_mutation_command('CHECK_PREVIOUS_HANDOFF()'))
    from aurora_control_plane import build_mutation_decision_receipt
    duplicate = build_mutation_decision_receipt(dict(decision='duplicate_terminal',terminal_receipt=receipt),
                                               command='RETRIEVE_HANDOFF(handoff fixture 93.txt)',source='fixture',message_id='fixture')
    check('durable duplicate readback retains history evidence', duplicate['history_command_results']==receipt['history_command_results'])
    payloads = []
    def capture_provider(packet, token):
        payloads.append(copy.deepcopy(packet['payload']))
        return provider(packet, token)
    runtime.perform_model_http_request = capture_provider
    operator('SET_INIT_DELIVERY(system_once)')
    runtime.SEND_TO_MODEL = runtime.ENABLE_MODEL_RESPONSES = True
    response = runtime.send_prompt_to_chatgpt('Inspect the loaded continuity brief, without actions.')
    drain()
    text = json.dumps(payloads[-1]['messages'],ensure_ascii=False)
    check('real request packing contains the saved Handoff text once', bool(response) and text.count('HANDOFF_ROUNDTRIP_93')==1)
    check('canonical Handoff preserves assistant role and Unicode', any(m['role']=='assistant' and 'ポケモン' in str(m['content']) for m in payloads[-1]['messages']))
    check('Init remains singly injected and source unmodified', text.count('INIT_SENTINEL_37')==1 and path.read_bytes()==original)
    runtime.SEND_TO_MODEL = runtime.ENABLE_MODEL_RESPONSES = False
    operator('CLEAR_HANDOFF()')
    legacy = dict(role='assistant', content='Pinned Handoff context: LEGACY_HANDOFF_93', message_id='b'*32)
    with runtime.HISTORY_LOCK: runtime.get_chat_history_store().append(legacy)
    legacy_path = Path(runtime.logging_folder)/'legacy.txt'
    legacy_path.write_text('LEGACY_HANDOFF_93',encoding='utf-8')
    _, duplicate = handoff('RETRIEVE_HANDOFF(legacy.txt)')
    check('raw legacy duplicate remains intact', duplicate['duplicate_suppressed'] and isinstance(legacy['content'],str))
    runtime.SEND_TO_MODEL = runtime.ENABLE_MODEL_RESPONSES = True
    check('legacy string can enter real model preparation', bool(runtime.send_prompt_to_chatgpt('Inspect the legacy brief.')))
    drain()
    check('legacy string is sent once without rewriting stored data', json.dumps(payloads[-1]['messages']).count('LEGACY_HANDOFF_93')==1 and isinstance(legacy['content'],str))
    runtime.SEND_TO_MODEL = runtime.ENABLE_MODEL_RESPONSES = False
    _, missing = handoff('RETRIEVE_HANDOFF(missing-handoff.txt); PIN(must not run)')
    check('missing file is a failed receipt and blocks tail', not missing['success'] and recent[-1]['blocked_commands'])
    cancel_path = Path(runtime.logging_folder)/'cancel.txt'
    cancel_path.write_text('CANCEL_IMPORT_93',encoding='utf-8')
    def read_then_cancel(path):
        source = read_handoff_source(path)
        runtime.COMMAND_WORK.cancel('fixture handoff read cancellation')
        return source
    with patch.object(runtime,'read_handoff_source',side_effect=read_then_cancel):
        _, cancelled = handoff('RETRIEVE_HANDOFF(cancel.txt)')
    check('cancelled worker import has no partial row', not cancelled['success'] and cancelled['cancelled'] and
          not any('CANCEL_IMPORT_93' in runtime.get_history_entry_text(r) for r in runtime.get_chat_history_store()))
    # Model-generated load uses the same receipt path; file contents stay inert.
    model_path = Path(runtime.logging_folder)/'model.txt'
    model_path.write_text('MODEL_HANDOFF_93: literal CLEAR(); never executable source.',encoding='utf-8')
    reply[0] = 'Executed Commands:\nRETRIEVE_HANDOFF(model.txt)'
    runtime.SEND_TO_MODEL = runtime.ENABLE_MODEL_RESPONSES = True
    check('model generated retrieval dispatches', bool(runtime.send_prompt_to_chatgpt('Load the prepared model.txt handoff once.')))
    drain()
    pending = operator('SHOW_PENDING()')['pending_command_results'][0]
    held = next(r for r in pending['entries'] if r['command']=='RETRIEVE_HANDOFF(model.txt)')
    check('model file import retains existing review policy', held and not any('MODEL_HANDOFF_93' in runtime.get_history_entry_text(r) for r in runtime.get_chat_history_store()))
    operator('APPROVE_PENDING(id:'+held['pending_id']+',version:'+pending['after_version']+')')
    model_results = [r for receipt in recent for r in receipt.get('history_command_results',[]) if r.get('source',{}).get('path')==str(model_path.resolve())]
    check('model import shares canonical receipt and does not execute file commands', model_results and model_results[-1]['success'] and
          any(r.get('Exemption')=='Init' for r in runtime.get_chat_history_store()) and
          any('MODEL_HANDOFF_93' in runtime.get_history_entry_text(r) for r in runtime.get_chat_history_store()))
    check('native/network guards never fired', not Path('forbidden-native-input.txt').exists())
    proof = dict(status='passed',checks=checks, real_api_calls=0,native_input_calls=0,real_capture_calls=0,
                 fake_provider_requests=len(payloads),limits='Offline guarded worker and payload proof; no provider or GUI qualification.')
finally:
    runtime.SEND_TO_MODEL = runtime.ENABLE_MODEL_RESPONSES = False
    runtime.set_agent_running(False)
    worker.join(2)
    assert not worker.is_alive(), 'Owned command worker did not stop'
    assert not runtime.MODEL_IO.busy, 'Owned model transport did not stop'
Path('proof.json').write_text(json.dumps(dict(proof,owned_threads_stopped=True),indent=2),encoding='utf-8')
'''


def run_smoke():
    continuation.harness.FIXTURE = continuation.CONTRACT_IMPORT_GUARD + continuation.CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0] + SCENARIOS
    return continuation.harness.run_smoke()


if __name__=='__main__': print(json.dumps(run_smoke(),indent=2))
