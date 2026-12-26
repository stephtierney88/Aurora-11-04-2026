"""Complete guarded runtime restarts around real recovery archive commitment.

All storage and inboxes are synthetic. Parent-enforced deadlines own each child;
the real main/admission/command workers run, while provider/native I/O is guarded.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from offline_panel_smoke import COPY_FILES, ROOT
from offline_runtime_smoke import CONTRACT_IMPORT_GUARD, CONTRACT_FIXTURE


FIXTURE = CONTRACT_IMPORT_GUARD + CONTRACT_FIXTURE.rsplit('runtime.main()', 1)[0] + r'''
import json
import os
import aurora_input_recovery as recovery
runtime.pyautogui.position = lambda: SimpleNamespace(x=0, y=0)
original_replace = recovery.os.replace

def crash_boundary_replace(source, target):
    armed = Path('arm-archive-boundary')
    if Path(target).name != 'aurora_input_recovery.json' or not armed.exists():
        return original_replace(source, target)
    boundary = armed.read_text()
    armed.unlink()
    if boundary == 'after':
        original_replace(source, target)
    elif boundary != 'before':
        raise AssertionError('Invalid synthetic boundary')
    Path('archive-boundary-entered').write_text(boundary)
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        time.sleep(.02)
    raise AssertionError('Parent did not terminate bounded archive fixture')

recovery.os.replace = crash_boundary_replace
try:
    runtime.main()
except Exception as error:
    Path('startup-failure.json').write_text(json.dumps(dict(
        pid=os.getpid(), error_type=type(error).__name__,
        owner_absent=runtime.INPUT_RECOVERY is None,
        queue_empty=runtime.get_input_queue_store().empty(),
        model_busy=runtime.MODEL_IO.busy)))
    raise
'''


def run_smoke():
    sys.path.insert(0, str(ROOT))
    import psutil
    from aurora_control_plane import (append_bridge_request, append_jsonl_record,
        control_plane_paths, journal_offsets, read_jsonl_from, wait_for_command_receipt)

    started = time.monotonic()
    deadline = started + 240
    checks, ownership, children = [], [], []
    process = None

    def check(name, condition):
        assert condition, name
        checks.append(name)

    with tempfile.TemporaryDirectory(dir=ROOT, prefix='.aurora-archive-restart-') as directory:
        work = Path(directory).resolve()
        assert work.parent == ROOT.resolve()
        paths = control_plane_paths(work)
        store = work / 'aurora_input_recovery.json'
        for name in COPY_FILES:
            shutil.copy2(ROOT / name, work / name)
        (work / 'fixture.py').write_text(FIXTURE, encoding='utf-8')
        env = dict(os.environ, AURORA_INPUT_RECOVERY='durable', AURORA_INPUT_RECOVERY_ARCHIVES='verified',
                   AURORA_ENABLE_TEXT_INPUT_PROCESS='0', AURORA_AUTH_MODE='api_key',
                   PYTHONUNBUFFERED='1', AURORA_PYTHON=sys.executable)
        flags = ['--offline', '--lock-live', '--no-ui', '--no-live-init', '--init-mode', 'skip',
                 '--no-chat-log-echo', '--no-smoke-test', '--no-sound', '--action-mode', 'none']

        def state():
            try:
                return json.loads((work / 'aurora_control_panel_state.json').read_text(encoding='utf-8-sig'))
            except (OSError, ValueError):
                return {}

        def until(predicate, label, seconds=18):
            stop_at = min(deadline, time.monotonic() + seconds)
            while time.monotonic() < stop_at:
                value = predicate()
                if value:
                    return value
                if process.poll() is not None:
                    break
                time.sleep(.04)
            log = (work / f'runtime-{len(ownership)}.log').read_text(encoding='utf-8', errors='replace')
            raise AssertionError(label + ': ' + log[-3500:])

        def command(text, success=True, request_id=None):
            offsets = journal_offsets(work)
            request = append_bridge_request(work, text, raw=True, client_id='archive_restart', request_id=request_id)
            receipt = wait_for_command_receipt(work, request['request_id'], client_id=request['client_id'],
                offsets=offsets, timeout_seconds=min(12, max(.1, deadline-time.monotonic())))
            results = receipt.get('memory_command_results') or []
            check(text.split('(')[0] + ' receipt', receipt.get('terminal') and bool(results) and results[0]['success'] is success)
            return results[0], request, receipt

        def readback(text):
            return command(text)[0]['readback']

        def page():
            return readback('SHOW_INPUT_RECOVERY(0,20)')

        def launch(label, support='verified', fails=False):
            nonlocal process
            assert process is None or process.poll() is not None
            assert time.monotonic() < deadline
            for name in ('startup-failure.json', 'archive-boundary-entered', 'arm-archive-boundary'):
                (work / name).unlink(missing_ok=True)
            before = store.read_bytes() if store.exists() else None
            index = len(ownership) + 1
            with (work / f'runtime-{index}.log').open('w', encoding='utf-8') as log:
                process = subprocess.Popen([sys.executable, str(work/'fixture.py'), *flags], cwd=work,
                    env=dict(env, AURORA_INPUT_RECOVERY_ARCHIVES=support), stdout=log, stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            ownership.append(dict(label=label, pid=process.pid,
                started_at_epoch=psutil.Process(process.pid).create_time(), fixture_path=str(work)))
            if fails:
                process.wait(timeout=min(18, max(.1, deadline-time.monotonic())))
                ownership[-1]['exit_code'] = process.returncode
                failure = json.loads((work/'startup-failure.json').read_text())
                ready = state()['conversation_io']['input_recovery_readiness']
                check(label + ': startup rejects before owner/queue/model dispatch',
                    process.returncode != 0 and failure['pid'] == process.pid and failure['owner_absent']
                    and failure['queue_empty'] and not failure['model_busy']
                    and ready['store_state'] == 'not_open' and not ready['records_available']
                    and ready['diagnostic']['operation'] == 'open')
                check(label + ': original active bytes preserved', store.read_bytes() == before)
                return
            until(lambda: state().get('processes', {}).get('runtime', {}).get('pid') == process.pid
                and state().get('modes', {}).get('input_recovery') == 'durable', label + ': fresh export')
            check(label + ': offline locked startup with explicit archive support',
                not state()['modes']['live'] and state()['locks']['live']
                and readback('SHOW_INPUT_RECOVERY_STATUS()')['archive_support']['effective_mode'] == support)

        def stop(crash=False):
            if process is None or process.poll() is not None:
                return
            parent = psutil.Process(process.pid)
            assert abs(parent.create_time()-ownership[-1]['started_at_epoch']) < .01
            owned = [dict(pid=p.pid, started_at_epoch=p.create_time()) for p in parent.children(recursive=True)]
            children.extend(owned)
            if crash:
                subprocess.run(['taskkill.exe', '/PID', str(process.pid), '/T', '/F'],
                               capture_output=True, timeout=10, check=True)
            else:
                append_bridge_request(work, 'SHUTDOWN_RUNTIME()', raw=True, client_id='archive_restart_cleanup')
            process.wait(timeout=12)
            ownership[-1].update(exit_code=process.returncode, intentional_crash=crash)
            for child in owned:
                try:
                    p = psutil.Process(child['pid'])
                    if abs(p.create_time()-child['started_at_epoch']) < .01:
                        p.wait(timeout=5)
                except psutil.NoSuchProcess:
                    pass

        def bridge_event(request, event):
            offsets = journal_offsets(work)
            append_jsonl_record(paths['inbox'], request)
            return until(lambda: next((r for r in read_jsonl_from(paths['bridge_log'], offsets['bridge_log'])[0]
                if r.get('request_id') == request['request_id'] and r.get('event') == event), None), event)

        def duplicates(originals):
            for request in originals:
                event = bridge_event(request, 'message_ingested')
                check('archived/active original stays suppressed', event.get('delivery_status') == 'recovery_retained')
            offsets = journal_offsets(work)
            conflict = dict(originals[0], text='changed synthetic payload')
            append_jsonl_record(paths['inbox'], conflict)
            receipt = wait_for_command_receipt(work, conflict['request_id'], client_id=conflict['client_id'],
                                               offsets=offsets, timeout_seconds=12)
            check('archived identity payload conflict rejects', receipt.get('status') == 'rejected')
            readback('SHOW_INPUT_RECOVERY_STATUS()')
            check('no duplicate input enqueued or replayed', state()['conversation_io']['queued_input_count'] == 0)

        def interrupted_apply(boundary):
            preview = readback('PREVIEW_INPUT_RECOVERY_ARCHIVE_ACTIVATION(1)')
            before = store.read_bytes()
            (work/'arm-archive-boundary').write_text(boundary)
            request = append_bridge_request(work, preview['apply_command'], raw=True, client_id='archive_restart')
            until(lambda: (work/'archive-boundary-entered').exists(), boundary + ' replacement barrier')
            observed = store.read_bytes()
            check(boundary + ': exact boundary reached', (work/'archive-boundary-entered').read_text() == boundary)
            check(boundary + ': whole snapshot publication', (observed == before) if boundary == 'before' else
                len(json.loads(observed)['archives']) == len(json.loads(before)['archives']) + 1)
            stop(crash=True)
            return request, before, observed

        try:
            launch('seed')
            originals = []
            for n in range(3):
                originals.append(append_bridge_request(work, f'Archive restart synthetic input {n}',
                    raw=False, client_id='archive_restart_input'))
                until(lambda: state().get('conversation_io', {}).get('queued_input_count') == 1, 'synthetic input admitted')
                row = next(row for row in page()['entries'] if row['phase'] == 'queued')
                command(f"CANCEL_QUEUED_INPUT({row['entry_id']},{row['version']})")
            compact = readback('PREVIEW_INPUT_RECOVERY_COMPACTION(0,20)')
            command(compact['apply_command'])
            before = store.read_bytes()
            preview = readback('PREVIEW_INPUT_RECOVERY_ARCHIVE_ACTIVATION(1)')
            result, committed_request, receipt = command(preview['apply_command'])
            original_path = store.with_name(store.name+'.originals') / result['after']['original']['filename']
            check('real command activates v3 and preserves exact original', result['activation_state'] == 'committed'
                and original_path.read_bytes() == before and json.loads(store.read_bytes())['schema_version'] == 'aurora_input_recovery_v3')
            original_hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in original_path.parent.iterdir()}
            stale = readback('PREVIEW_INPUT_RECOVERY_ARCHIVE_ACTIVATION(1)')['apply_command']
            stop()
            launch('support off', support='off', fails=True)
            launch('verified reopen')
            command(stale, False)
            duplicates(originals)
            event = bridge_event(committed_request, 'mutation_duplicate_suppressed')
            check('committed activation receipt suppresses replay after restart', event['admission_status'] == 'duplicate_terminal')
            before_request, old_bytes, _ = interrupted_apply('before')
            launch('before-commit recovery')
            check('precommit crash retains exact active document', store.read_bytes() == old_bytes)
            report = readback('INSPECT_INPUT_RECOVERY_STORAGE(32)')
            check('precommit immutable remnants stay unactivated', report['declared_archive_identities'] == 1
                and any(x['relation'] == 'not_listed_in_initial_snapshot' for x in report['archives']['objects']))
            event = bridge_event(before_request, 'mutation_duplicate_suppressed')
            check('interrupted precommit request stays uncertain without replay', event['admission_status'] == 'duplicate_uncertain')
            # Deliberate fresh preview/envelope only after inspecting the unchanged snapshot.
            after_request, _, committed = interrupted_apply('after')
            launch('after-commit recovery')
            check('postcommit crash reloads exact committed document', store.read_bytes() == committed)
            event = bridge_event(after_request, 'mutation_duplicate_suppressed')
            check('lost activation acknowledgement remains uncertain without replay', event['admission_status'] == 'duplicate_uncertain')
            duplicates(originals)
            check('two archives coexist with remaining active identity',
                len(json.loads(store.read_bytes())['archives']) == 2 and page()['compacted'] == 1)
            check('earlier originals preserved byte-for-byte', all(
                hashlib.sha256((original_path.parent/name).read_bytes()).hexdigest() == digest
                for name, digest in original_hashes.items()))
            stop()
            descriptor = json.loads(store.read_bytes())['archives'][0]
            segment = store.with_name(store.name+'.archives') / descriptor['filename']
            exact = segment.read_bytes()
            missing = segment.with_suffix('.fixture-missing')
            segment.rename(missing)
            launch('missing reference', fails=True)
            missing.rename(segment)
            segment.write_bytes(exact[:-1] + (b'!' if exact[-1:] != b'!' else b'?'))
            launch('same-size corrupt reference', fails=True)
            segment.write_bytes(exact)
            launch('explicit synthetic evidence repair')
            duplicates(originals)
            report = readback('INSPECT_INPUT_RECOVERY_STORAGE(32)')
            check('verified restart retains identity references after repair', report['declared_archive_identities'] == 2
                and report['source_consistency'] == 'unchanged' and not report['contents_verified'])
            check('no native/provider guard touched throughout all starts', not (work/'forbidden-native-input.txt').exists())
            stop()
        finally:
            if process is not None and process.poll() is None:
                stop(crash=True)
        proof = dict(status='passed', checks=checks, check_count=len(checks), runtime_starts=len(ownership),
                     intentional_crashes=sum(x.get('intentional_crash', False) for x in ownership),
                     rejected_starts=sum(x['label'] in {'support off','missing reference','same-size corrupt reference'} for x in ownership),
                     real_api_calls=0, native_calls=0, fake_provider_calls=0,
                     ownership=ownership, owned_children=children, elapsed_seconds=round(time.monotonic()-started,3))
    proof['fixture_removed'] = not work.exists()
    return proof


if __name__ == '__main__':
    print(json.dumps(run_smoke(), indent=2))
