"""Guarded runtime wrappers with an explicitly injected opt-in v3 fixture store.

The default runtime must reject v3. This does not enable a production setting or
implement archive activation; fixture construction is deliberately separate.
"""
import json
import offline_recovery_archive_smoke as archive


LOOKUP_SCENARIOS = r'''
    from aurora_input_recovery import ARCHIVE_SCHEMA
    store = runtime.INPUT_RECOVERY
    candidate = store.archive_preview(1)
    staged = store.stage_archive_segment(1, candidate['source_version'])
    descriptor = staged['descriptor']
    store_path = store.path
    segment_path = store_path.with_name(store_path.name + '.archives') / descriptor['filename']
    segment_bytes = segment_path.read_bytes()
    manifest = json.loads(store_path.read_bytes())
    manifest['schema_version'] = ARCHIVE_SCHEMA
    manifest['archives'] = [descriptor]
    for key in candidate['selected_entry_ids']:
        del manifest['tombstones'][key]
    store.close(); runtime.INPUT_RECOVERY = None
    # Test-only manifest construction. Production activation is not implemented.
    store_path.write_text(json.dumps(manifest), encoding='utf-8')
    original = store_path.read_bytes()
    try: runtime.get_input_recovery()
    except ValueError: pass
    else: raise AssertionError('default runtime must not silently enable v3')
    check('default runtime rejects v3 and preserves original evidence',
          store_path.read_bytes() == original and runtime.INPUT_RECOVERY is None and not calls)
    runtime.INPUT_RECOVERY = runtime.InputRecovery(store_path, allow_archives=True,
                                                  diagnostics=runtime.INPUT_RECOVERY_DIAGNOSTICS)
    store = runtime.INPUT_RECOVERY
    status = run('SHOW_INPUT_RECOVERY_STATUS()')['memory_command_results'][0]['readback']
    check('shared status labels verified archive evidence separately',
          status['summary']['archive']['referenced_segments'] == 1
          and status['summary']['archive']['last_verification']['state'] == 'passed'
          and not status['summary']['archive']['activation_available'])
    check('archived original cannot enter runtime queue',
          not runtime.queue_recoverable_input(row['text'], row['original_identity'])
          and runtime.get_input_queue_store().empty())
    try: runtime.queue_recoverable_input('changed archived payload', row['original_identity'])
    except ValueError: pass
    else: raise AssertionError('archived identity conflict must reject')
    check('archived conflict leaves queue empty', runtime.get_input_queue_store().empty())
    identity = dict(client_id='lookup-fixture', request_id='new', message_id='new')
    check('new identified input can enter opt-in fixture queue', runtime.queue_recoverable_input('new v3 work', identity))
    queued = tuple(runtime.get_input_queue_store().queue)
    before = store_path.read_bytes()
    segment_path.unlink()
    runtime.SEND_TO_MODEL = runtime.ENABLE_MODEL_RESPONSES = True
    try: runtime.handle_queued_input('', '')
    except FileNotFoundError: pass
    else: raise AssertionError('claim cannot dispatch with missing archive')
    finally: runtime.SEND_TO_MODEL = runtime.ENABLE_MODEL_RESPONSES = False
    check('missing archive blocks dispatch and preserves FIFO identities',
          tuple(runtime.get_input_queue_store().queue) == queued
          and runtime.get_input_queue_store().queue[0] is queued[0]
          and store_path.read_bytes() == before and not calls)
    status = run('SHOW_INPUT_RECOVERY_STATUS()')['memory_command_results'][0]['readback']
    check('cached status exposes failure without pretending current health',
          status['summary']['archive']['last_verification']['state'] == 'failed'
          and status['summary']['archive']['last_verification']['identity_count'] is None)
    segment_path.write_bytes(segment_bytes)
    selected = next(item for item in rows() if item['original_identity'] == identity)
    run(act('CANCEL_QUEUED_INPUT', selected))
    check('explicit cancellation after repair preserves manifest and stops queue',
          runtime.get_input_queue_store().empty()
          and json.loads(store_path.read_bytes())['archives'] == [descriptor])
    store.close()
    runtime.INPUT_RECOVERY = runtime.InputRecovery(store_path, allow_archives=True)
    check('opt-in reopen keeps archived duplicate protection',
          not runtime.queue_recoverable_input(row['text'], row['original_identity']))
    check('lookup scenario has no provider or native calls', not calls and not Path('forbidden-native-input.txt').exists())
'''


def run_smoke():
    marker = "    proof=dict(status='passed'"
    scenarios = archive.SCENARIOS.replace(marker, LOOKUP_SCENARIOS + '\n' + marker, 1)
    assert scenarios != archive.SCENARIOS
    archive.harness.FIXTURE = (archive.delivery.FIXTURE.split('proof = {}', 1)[0]
        + archive.recovery.SCENARIOS.split('try:\n    run', 1)[0] + scenarios)
    return archive.harness.run_smoke()


if __name__ == '__main__': print(json.dumps(run_smoke(), indent=2))
