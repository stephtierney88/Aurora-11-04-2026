"""Guarded attribution and interleaved service-only archive parsing comparisons.

Provisioning and cProfile diagnostics are excluded from quiet samples. New
processes are independent repeats, not OS-cache-cold trials.
"""
import argparse
import cProfile
import hashlib
import json
import os
from pathlib import Path
import platform
import pstats
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import aurora_input_recovery as recovery
from offline_recovery_archive_costs import build_fixture, identity, payload, fingerprint
import psutil


def worker(work, mode, profile):
    def deny_network(event, args):
        if event in {'socket.connect', 'socket.bind', 'socket.getaddrinfo', 'socket.sendto'}:
            raise AssertionError('Network is forbidden in this fixture')
    sys.addaudithook(deny_network)
    if mode == 'python_digest':
        # Exact previous production predicate; one mechanism changes in A/B.
        recovery.is_digest = lambda value: (isinstance(value, str) and len(value) == 64
            and all(c in '0123456789abcdef' for c in value))
    samples = {}
    def timed(name, call):
        cpu, start = time.process_time(), time.perf_counter()
        result = call()
        samples.setdefault(name, []).append(dict(wall_ms=(time.perf_counter()-start)*1000,
                                                  cpu_ms=(time.process_time()-cpu)*1000))
        return result
    setup = time.perf_counter()
    path, shape = build_fixture(work, profile)
    setup_seconds = time.perf_counter()-setup
    owner = recovery.InputRecovery(path, allow_archives=True)
    try:
        preview = owner.archive_activation_preview(shape['active_identities'])
        original = path.read_bytes()
        applied = timed('activation', lambda: owner.activate_archive(shape['active_identities'], preview['version']))
        assert recovery.read_recovery_original(path.with_name(path.name+'.originals'), applied['original']) == original
    finally:
        owner.close()
    before = fingerprint(path)
    owner = timed('open', lambda: recovery.InputRecovery(path, allow_archives=True))
    try:
        for _ in range(3):
            assert timed('duplicate', lambda: owner.admit(payload(0), identity(0))) is False
        functions = []
        if mode == 'profile':
            profiler = cProfile.Profile()
            profiler.enable()
            assert owner.admit(payload(0), identity(0)) is False
            profiler.disable()
            stats = pstats.Stats(profiler)
            for (filename, line, name), (primitive, calls, own, cumulative, callers) in stats.stats.items():
                functions.append(dict(file=Path(filename).name, line=line, name=name,
                    calls=calls, own_ms=own*1000, cumulative_ms=cumulative*1000))
            functions.sort(key=lambda row: row['cumulative_ms'], reverse=True)
        assert fingerprint(path) == before
        memory = psutil.Process().memory_info()
        return dict(mode=mode, profile=profile, setup_seconds=setup_seconds, samples=samples, functions=functions,
                    segments=len(owner.archives), identities=sum(d['record_count'] for d in owner.archives),
                    encoded_bytes=sum(d['bytes'] for d in owner.archives),
                    rss_bytes=memory.rss, peak_working_set_bytes=getattr(memory, 'peak_wset', None),
                    tree_unchanged=True)
    finally:
        owner.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--worker', choices=['profile', 'python_digest', 'compiled_digest'])
    parser.add_argument('--profile', default='limit', choices=['limit', 'representative'])
    parser.add_argument('--work')
    parser.add_argument('--compare', action='store_true')
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    if args.worker:
        Path(args.output).write_text(json.dumps(worker(Path(args.work), args.worker, args.profile), indent=2))
        return
    trials, ownership = [], []
    schedule = ([(profile, policy) for profile in ('representative', 'limit')
                 for policy in ('python_digest', 'compiled_digest', 'compiled_digest', 'python_digest')]
                if args.compare else [('limit', 'profile')])
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='.aurora-archive-parse-', dir=ROOT) as temporary:
        root = Path(temporary)
        for number, (profile, policy) in enumerate(schedule):
            work = root/str(number);work.mkdir()
            output = work/'result.json'
            child = subprocess.Popen([sys.executable, '-X', 'utf8', __file__, '--worker', policy,
                '--profile', profile, '--work', str(work), '--output', str(output)],
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            owned = dict(pid=child.pid, created_at=psutil.Process(child.pid).create_time(), fixture=str(work))
            ownership.append(owned)
            try:
                stdout, stderr = child.communicate(timeout=55)
                owned['exit_code'] = child.returncode
                if child.returncode:
                    raise RuntimeError(stderr.decode('utf-8', errors='replace'))
                trials.append(json.loads(output.read_text()))
            finally:
                if child.poll() is None:child.kill();child.wait(timeout=5)
                owned['exited'] = child.poll() is not None
            if time.monotonic()-start > 300:raise TimeoutError('Bounded experiment deadline')
    for owned in ownership:
        owned['fixture_removed'] = not Path(owned['fixture']).exists()
        owned['same_process_absent'] = (not psutil.pid_exists(owned['pid']) or
            psutil.Process(owned['pid']).create_time() != owned['created_at'])
    result = dict(python=sys.version, platform=platform.platform(),
        service_sha256=hashlib.sha256((ROOT/'aurora_input_recovery.py').read_bytes()).hexdigest(),
        elapsed_seconds=time.monotonic()-start, trials=trials, ownership=ownership)
    Path(args.output).write_text(json.dumps(result, indent=2))
    print(json.dumps(dict(trials=len(trials), cleaned=all(o['fixture_removed'] and o['same_process_absent'] for o in ownership),
                          elapsed_seconds=result['elapsed_seconds'])))


if __name__ == '__main__':
    main()
