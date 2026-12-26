"""Guarded runtime wrappers around real internal opt-in archive activation.

Only the constructor opt-in is injected; the source transition uses the service.
No production activation command, setting, provider or native input is enabled.
"""
import json
import offline_recovery_archive_lookup_smoke as lookup


ACTIVATION_SETUP = r'''
    from aurora_input_recovery import ARCHIVE_SCHEMA, read_recovery_original
    store = runtime.INPUT_RECOVERY
    store_path = store.path
    original_before = store_path.read_bytes()
    store.close()
    runtime.INPUT_RECOVERY = runtime.InputRecovery(store_path, allow_archives=True,
                                                  diagnostics=runtime.INPUT_RECOVERY_DIAGNOSTICS)
    store = runtime.INPUT_RECOVERY
    preview = store.archive_activation_preview(1)
    check('activation preview does not replace the source or create original copies',
          store_path.read_bytes() == original_before
          and not store_path.with_name(store_path.name + '.originals').exists())
    activated = store.activate_archive(1, preview['version'])
    descriptor = activated['segment']
    segment_path = store_path.with_name(store_path.name + '.archives') / descriptor['filename']
    segment_bytes = segment_path.read_bytes()
    check('internal opt-in activation commits reference and reduced index together',
          activated['status'] == 'activated' and activated['actual_slots_freed'] == 1
          and store.schema == ARCHIVE_SCHEMA and len(store.tombstones) == 0
          and json.loads(store_path.read_bytes())['archives'] == [descriptor])
    check('original snapshot is byte-for-byte preserved and linked',
          read_recovery_original(store_path.with_name(store_path.name + '.originals'), activated['original']) == original_before
          and json.loads(store_path.read_bytes())['archive_origin'] == activated['original'])
    committed = store_path.read_bytes()
    try: store.activate_archive(1, preview['version'])
    except ValueError: pass
    else: raise AssertionError('repeated activation must not silently run again')
    check('repeated activation preserves committed state and performs no model work',
          store_path.read_bytes() == committed and runtime.get_input_queue_store().empty() and not calls)
    store.close(); runtime.INPUT_RECOVERY = None
    original = store_path.read_bytes()
'''


def run_smoke():
    marker = "    original = store_path.read_bytes()\n"
    assert marker in lookup.LOOKUP_SCENARIOS
    tail = lookup.LOOKUP_SCENARIOS.split(marker, 1)[1]
    scenarios = lookup.archive.SCENARIOS.replace("    proof=dict(status='passed'",
        ACTIVATION_SETUP + tail + "\n    proof=dict(status='passed'", 1)
    lookup.archive.harness.FIXTURE = (lookup.archive.delivery.FIXTURE.split('proof = {}', 1)[0]
        + lookup.archive.recovery.SCENARIOS.split('try:\n    run', 1)[0] + scenarios)
    return lookup.archive.harness.run_smoke()


if __name__ == '__main__': print(json.dumps(run_smoke(), indent=2))
