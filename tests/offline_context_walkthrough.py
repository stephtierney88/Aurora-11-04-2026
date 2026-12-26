"""Bounded visible Context QA in an isolated copy; no provider or desktop actions.

Close the panel, or create STOP in the printed fixture directory, to clean up.
Use --hidden-check for a brief construction/geometry check without native input.
Use --archive to start at the synthetic catalogue's metadata, without reading bodies.
"""
from __future__ import annotations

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


def worker(work, hidden=False, archive=False):
    os.chdir(work)
    sys.path.insert(0, str(work))
    exec(CONTRACT_IMPORT_GUARD, globals())
    import aurora2_control_panel as panel
    panel.save_layout_preferences(panel.LAYOUT_PATH, {'maximized': False, 'workspace_layout': 'open', 'settings_mode': 'hidden'})
    panel.write_pid_file(panel.CONTROL_PANEL_PID_PATH, os.getpid())
    app = panel.AuroraControlPanel()
    app.title('Aurora — isolated Context walkthrough (no model calls)')
    app.geometry('1200x800+60+60')
    errors = []
    app.report_callback_exception = lambda kind, value, trace: errors.append(f'{kind.__name__}: {value}')
    app.show_tab('Context')
    if archive:
        def open_archive():
            browser=app.switchboard.summary_panel.transcript_dialog()
            browser.load_catalog(work/'synthetic-transcript'/'exports'/'catalog-walkthrough.json')
        app.after(1000,open_archive)
    if hidden:
        app.withdraw()
    deadline = time.monotonic() + (6 if hidden else 900)

    def bounded_close():
        if (work / 'STOP').exists() or time.monotonic() >= deadline:
            app.on_close()
        elif not app._closing:
            app.after(500, bounded_close)

    app.after(500, bounded_close)
    try:
        app.mainloop()
    finally:
        if not app._closing:
            app.on_close()
        (work / 'walkthrough-proof.json').write_text(json.dumps({'callback_errors': errors, 'hidden': hidden, 'archive_metadata_start':archive}), encoding='utf-8')
    assert not errors, errors


def run_walkthrough(proof_path, hidden=False, archive=False):
    result = {'scope': 'isolated Context GUI, synthetic sources, guarded runtime'}
    processes = []
    with tempfile.TemporaryDirectory(dir=ROOT, prefix='.aurora-context-walkthrough-') as folder:
        work = Path(folder).resolve()
        assert ROOT.resolve() in work.parents
        try:
            for name in COPY_FILES:
                shutil.copy2(ROOT / name, work / name)
            (work / 'panel_runtime_fixture.py').write_text(CONTRACT_IMPORT_GUARD + CONTRACT_FIXTURE, encoding='utf-8')
            sys.path.insert(0, str(ROOT))
            from aurora_summary_context import SummaryWorkspace
            workspace = SummaryWorkspace(work / 'aurora_context')
            source = workspace.create('Project guide\nUse the project map to find detailed plans.\n' * 20,
                                      'Project guide', description='A small guide to the project and its references.', keywords=['guide', 'navigation'])
            workspace.create('Keep this as reference material unless explicitly attached.\n' * 15,
                             'Historical observations — reference only', description='Synthetic historical context for GUI testing.')
            workspace.create('A second guide with a different identity.', 'Project guide', description='Duplicate labels must remain distinguishable.')
            from aurora_transcript_store import TranscriptStore
            from aurora_transcript_archive import TranscriptArchive
            from aurora_transcript_runtime import TranscriptRecorder
            store = TranscriptStore(work / 'synthetic-transcript')
            recorder = TranscriptRecorder(store, 'full_text');recorder.conversation_id = 'walkthrough'
            rows = [dict(message_id='fixture-user',role='user',content='Please inspect the archive, then keep the original files.'),
                    dict(message_id='fixture-assistant',role='assistant',content='I will check the source catalogue first.',model='fixture-model',model_source='requested')]
            recorder.baseline(rows)
            for n in range(5):
                revised = [dict(row) for row in rows]
                if n==1:revised.pop(0)
                else:revised[-1]['content'] = f'Synthetic revision {n}: verified historical text is separate from active context.'
                ticket = recorder.begin(rows,revised,'delete' if n==1 else 'edit','fixture-operator',{})
                recorder.finish(ticket,True);rows = revised
            recorder.append('recording_stopped',dict(reason='Synthetic walkthrough complete.'))
            sealed = TranscriptArchive(store.root).seal('walkthrough', metadata={'title': 'Context walkthrough', 'segment_keywords': ['synthetic', 'context']})
            env = dict(os.environ, AURORA_ENABLE_TEXT_INPUT_PROCESS='0', AURORA_AUTH_MODE='api_key',
                       AURORA_READBACK_SCOPE='discovery', PYTHONUNBUFFERED='1', AURORA_PYTHON=sys.executable)
            # Credentials are unnecessary even though all network calls are guarded.
            for name in ('OPENAI_API_KEY', 'OPENAI_2023_API_KEY'):
                env.pop(name, None)
            flags = ['--offline', '--lock-live', '--no-ui', '--no-live-init', '--init-mode', 'skip',
                     '--no-chat-log-echo', '--no-smoke-test', '--no-sound', '--action-mode', 'none']
            with (work / 'runtime.log').open('w', encoding='utf-8') as log:
                started = time.time()
                runtime = subprocess.Popen([sys.executable, str(work / 'panel_runtime_fixture.py'), *flags], cwd=work, env=env,
                    stdout=log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
                processes.append(runtime)
                ownership = {'fixture_path': str(work), 'runtime_pid': runtime.pid, 'runtime_started_at_epoch': started}
                with (work / 'panel.log').open('w', encoding='utf-8') as panel_log:
                    command = [sys.executable, str(Path(__file__).resolve()), '--worker', str(work)]
                    if hidden:
                        command.append('--hidden-check')
                    if archive:
                        command.append('--archive')
                    started = time.time()
                    gui = subprocess.Popen(command, cwd=work, env=env, stdout=panel_log, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
                    processes.append(gui)
                    ownership.update(panel_pid=gui.pid, panel_started_at_epoch=started)
                    print(json.dumps(dict(ownership, source_id=source['id'], archive=sealed['catalog_path'])), flush=True)
                    result['fixture_catalogue']=sealed['catalog_path']
                    result['ownership'] = ownership
                    gui.wait(timeout=940)
                assert gui.returncode == 0, (work / 'panel.log').read_text(errors='replace')[-5000:]
                result.update(json.loads((work / 'walkthrough-proof.json').read_text()))
                from aurora_control_plane import append_bridge_request
                append_bridge_request(work, 'SHUTDOWN_RUNTIME()', raw=True, client_id='context_walkthrough_cleanup')
                runtime.wait(timeout=15)
                assert runtime.returncode == 0
                result['guards_clear'] = not (work / 'forbidden-native-input.txt').exists()
                assert result['guards_clear'], 'An offline guard was triggered'
        finally:
            for process in reversed(processes):
                if process.poll() is None:
                    subprocess.run(['taskkill.exe', '/PID', str(process.pid), '/T', '/F'], capture_output=True, timeout=10)
                    process.wait(timeout=10)
            result['owned_processes_stopped'] = all(p.poll() is not None for p in processes)
    result['fixture_removed'] = not work.exists()
    Path(proof_path).write_text(json.dumps(result, indent=2), encoding='utf-8')
    return result


if __name__ == '__main__':
    if '--worker' in sys.argv:
        worker(Path(sys.argv[sys.argv.index('--worker') + 1]), '--hidden-check' in sys.argv, '--archive' in sys.argv)
    else:
        proof = sys.argv[sys.argv.index('--proof') + 1]
        print(json.dumps(run_walkthrough(proof, '--hidden-check' in sys.argv, '--archive' in sys.argv), indent=2))
