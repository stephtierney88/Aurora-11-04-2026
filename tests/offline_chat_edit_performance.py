"""Measure a complete reviewed edit on disposable NTFS files and fake transport.

Run in its own process with python -B -m tests.offline_chat_edit_performance.
Use --observe only for call attribution. Quiet run time includes neither fixture
construction nor seeding. No runtime launch, network, external files or UI.
"""
import argparse
from collections import Counter
from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from unittest.mock import patch

from aurora_chat_catalog import ChatCatalog
from aurora_chat_history import ChatHistory
from aurora_chat_workspace_results import ChatWorkspaceResults
from aurora_chat_edit_applications import ChatEditApplications
from tests.test_chat_edit_applications import EditApplicationTests


@contextmanager
def observe_calls(enabled, counts):
    """Separate observers from quiet measurements, including the worker thread."""
    def counted(cls, name):
        original = getattr(cls, name)
        label = cls.__name__ + "." + name

        def trace(*args, **kwargs):
            caller = sys._getframe(1).f_code.co_name
            with lock:
                counts[label + " via " + caller] += 1
            return original(*args, **kwargs)
        return patch.object(cls, name, trace)

    with ExitStack() as stack:
        if enabled:
            lock = threading.Lock()
            for cls, names in (
                (ChatHistory, ("_load", "_apply", "_matches_head", "_read_chain")),
                (ChatCatalog, ("_refresh",)),
                (ChatWorkspaceResults, ("check_current",)),
                (ChatEditApplications, ("_check",)),
            ):
                for name in names:
                    if hasattr(cls, name):
                        stack.enter_context(counted(cls, name))
        yield


def exercise(report, directory, *, setup=None, probe=None):
    test = EditApplicationTests()
    counts = Counter()
    stages = report["stages"]

    def stage(name, run):
        counts.clear()
        result = stages[name] = {}
        cpu = time.process_time()
        start = time.perf_counter()
        try:
            value = run()
        finally:
            result["wall_s"] = round(time.perf_counter() - start, 6)
            result["cpu_s"] = round(time.process_time() - cpu, 6)
            if report["observe"]:
                result["calls"] = dict(sorted(counts.items()))
        result["completed"] = True
        return value

    try:
        with patch.object(tempfile, "tempdir", str(directory)):
            test.setUp()
        test.assertTrue(test.target.resolve().is_relative_to(directory))
        test.assertTrue(test.catalog.root.resolve().is_relative_to(directory))
        report["workspace_depth"] = len(test.target.parent.parts)
        if setup is not None:
            setup(test, report)
        else:
            version = test.h.context()["version"]
            for index in range(report["revisions"]):
                config = dict(instructions="Offline revision %d" % index,
                              references=[dict(label="Test", text="x" * 1024)])
                version = test.h.save_context(config, expected_version=version,
                                              request_id="revision-%d" % index)["context"]["version"]
        with test.catalog._lock:
            saved = test.h._load()
            report.update(initial_events=len(saved["events"]), initial_payload_bytes=saved["bytes"])
        del saved
        if probe is not None:
            probe(test, report)
        if setup is not None:
            # The outer proposal includes selection and queueing. Measure the
            # contained runtime call separately without changing its budget.
            invoke = test.b.run_one
            def timed_runtime(row):
                start = time.perf_counter()
                try:
                    return invoke(row)
                finally:
                    report["proposal_runtime_s"] = round(time.perf_counter() - start, 6)
            test.b.run_one = timed_runtime
        # Keep read, proposal, publication, direct writer and journal real.
        # Only inference is scripted. Do not extend deadlines to make a run pass.
        with observe_calls(report["observe"], counts):
            stage("proposal", test.generate)
            before = test.target.read_bytes()
            preview = stage("preview", test.preview)
            test.assertTrue(preview["application_available"])
            test.assertEqual(test.target.read_bytes(), before)
            applied = stage("apply", lambda: test.apply(preview))
            test.assertEqual(applied["status"], "applied")
            test.assertFalse(applied["chat_publication_gap"])
            duplicate = stage("duplicate", lambda: test.apply(preview))
            test.assertTrue(duplicate["duplicate_suppressed"])
            status = stage("status", test.status)
        test.assertEqual(status["status"], "applied")
        test.assertEqual(status["result_reference"], applied["result_reference"])
        test.assertEqual(len(test.b.calls), 2)
        test.assertEqual(test.target.read_bytes(), b"new bytes")
        test.assertEqual(Path(applied["backup"]["path"]).read_bytes(), before)
        test.assertEqual(len(list(test.target.parent.glob(".aurora-original-*"))), 1)
        report.update(verified=True, scripted_requests=len(test.b.calls),
                      duplicate_suppressed=True, backups_verified=1)
    finally:
        try:
            if setup is not None and hasattr(test, "target"):
                report["observed_requests"] = len(test.b.calls)
                report["observed_backups"] = len(list(test.target.parent.glob(".aurora-original-*")))
                report["target_changed"] = test.target.is_file() and test.target.read_bytes() != b"Keep BLUE."
        finally:
            if not test.doCleanups():
                raise RuntimeError("Fixture cleanup failed.")
            report["owners_closed"] = True


def run(depth, revisions, observe):
    if os.name != "nt" or not 0 <= depth <= 10 or not 0 <= revisions <= 256:
        raise ValueError("Use Windows NTFS, 0–10 added folders and 0–256 context revisions.")
    report = dict(schema="aurora.offline-edit-measurement.v1", pid=os.getpid(),
                  started_ns=time.time_ns(), python=sys.version.split()[0], depth=depth,
                  revisions=revisions, observe=observe, stages={}, verified=False)
    root = None
    try:
        with tempfile.TemporaryDirectory(prefix="aw-") as scratch:
            root = Path(scratch).resolve()
            directory = root.joinpath(*("d%d" % i for i in range(depth)))
            directory.mkdir(parents=True, exist_ok=True)
            exercise(report, directory)
    except Exception as error:
        report["error_type"] = type(error).__name__
        report["verified"] = False
    finally:
        report["scratch_removed"] = root is not None and not root.exists()
        report["source_sha256"] = {
            name: hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest()
            for name, module in sorted(sys.modules.items())
            if name.startswith(("aurora_chat_", "aurora_direct_")) and getattr(module, "__file__", None)
        }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--depth", type=int, default=0)
    parser.add_argument("--revisions", type=int, default=0)
    parser.add_argument("--observe", action="store_true")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    with ExitStack() as stack:
        stream = stack.enter_context(args.report.open("x", encoding="utf-8")) if args.report else sys.stdout
        report = run(args.depth, args.revisions, args.observe)
        print(json.dumps(report, sort_keys=True), file=stream, flush=True)
    return 0 if report["verified"] and report["scratch_removed"] else 1


if __name__ == "__main__":
    sys.exit(main())
