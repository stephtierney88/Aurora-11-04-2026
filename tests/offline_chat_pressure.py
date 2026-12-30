"""Near-capacity reviewed edits on fresh synthetic Windows storage. No live runtime.

Run as python -B -m tests.offline_chat_pressure --chats 32 --revisions 480
--chars 16000 --report NEW.json. No deadline or authority overrides.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import traceback

from aurora_chat_catalog import MAX_CHATS
from aurora_chat_context import context_version, normalize_context
from aurora_chat_history import SCHEMA, MAX_EVENTS, MAX_BYTES, event_identity


def seed(history, count, chars):
    """Provision canonical context events via the real store, then fully replay them.

    Skip quadratic application setup only in this isolated, empty test transcript.
    Use actual public save/readback tests separately for write semantics.
    """
    with history.catalog._lock:
        state = history._load()
        assert len(state["events"]) == 1
        version = history.context()["version"]
        for i in range(1, count + 1):
            refs = [dict(label=f"Row {j}", text="x" * min(8000, chars - j * 8000))
                    for j in range((chars + 7999)//8000)]
            config = normalize_context(dict(instructions=f"Offline revision {i}", references=refs))
            after = context_version(history.scope, i, config)
            key = f"seed-{i}"
            body = dict(schema=SCHEMA, scope=history.scope, request_id=key, revision=i,
                        expected_version=version, version=after, config=config)
            history._store.append(history.chat_id, "chat_context_revision", body,
                                  event_id=event_identity(history.scope,"context",key), operation_id=key)
            version = after
        verified = history._load()
        assert len(verified["events"]) == count + 1 and verified["bytes"] <= MAX_BYTES
        assert history.context()["version"] == version


def provision(test, report):
    started = time.perf_counter()
    seed(test.h, report["revisions"], report["chars"])
    catalog = test.catalog
    for i in range(len(catalog._rows), report["chats"]):
        catalog.create(f"Other chat {i}", request_id=f"other-{i}")
    assert len(catalog._rows) == report["chats"]
    report["setup_s"] = round(time.perf_counter() - started, 6)


def sample(test, report):
    """Measure independent whole-owner operations separately from the edit."""
    h = test.h
    c = test.catalog
    probe = report["probes"] = {}
    state = h._load()
    head = state["head_hash"]
    with c._lock:
        for name, action in (("refresh", c._refresh), ("verified_head", lambda: h._matches_head(head)),
                             ("load", h._load), ("list", lambda: c.list_chats(limit=10))):
            samples = probe[name] = []
            for _ in range(3):
                start = time.perf_counter()
                outcome = action()
                samples.append(round(1000*(time.perf_counter()-start), 4))
                if name == "verified_head":
                    assert outcome
                elif name == "load":
                    assert outcome["head_hash"] == head
                del outcome
        if report["observe"]:
            from cProfile import Profile
            from pstats import Stats
            profile = Profile()
            profile.runcall(h._load)
            stats = Stats(profile).stats
            report["profile"] = [[Path(k[0]).name[:60], k[2][:52], v[1], round(v[2]*1000,3), round(v[3]*1000,3)]
                                 for k,v in sorted(stats.items(), key=lambda row:-row[1][2])[:24]]


def run(chats, revisions, chars, *, observe=False, depth=0):
    import psutil
    from tests.offline_chat_edit_performance import exercise
    if (os.name != "nt" or not 2 <= chats <= MAX_CHATS or not 0 <= revisions < MAX_EVENTS
            or not 0 <= chars <= 16000 or not 0 <= depth <= 10):
        raise ValueError("Choose 2–128 Chats, 0–511 revisions, 0–16000 reference characters and 0–10 extra folders.")
    proc = psutil.Process()
    report = dict(schema="aurora.chat-pressure.v1", pid=proc.pid, created=proc.create_time(),
                  chats=chats, revisions=revisions, chars=chars, depth=depth, observe=observe,
                  python=sys.version.split()[0], stages={}, verified=False)
    root = None
    try:
        with tempfile.TemporaryDirectory(prefix="aw-") as scratch:
            root = Path(scratch).resolve()
            directory = root.joinpath(*("d%d" % i for i in range(depth)))
            directory.mkdir(parents=True, exist_ok=True)
            exercise(report, directory, setup=provision, probe=sample)
    except Exception as error:
        report["error_type"] = type(error).__name__
        report["location"] = [[Path(f.f_code.co_filename).name, f.f_code.co_name, line]
                              for f,line in traceback.walk_tb(error.__traceback__)][-7:]
        report["verified"] = False
    finally:
        report["scratch_removed"] = root is not None and not root.exists()
        report["children_before_exit"] = [dict(pid=p.pid,created=p.create_time(),name=p.name())
                                          for p in proc.children(recursive=True) if p.is_running()]
        report["peak_working_set"] = proc.memory_info().peak_wset
        report["source_sha256"] = {
            n:hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest()
            for n,m in sorted(sys.modules.items()) if n.startswith(("aurora_chat_", "aurora_direct_",
                    "aurora_execution_history", "aurora_transcript_store", "aurora_control_plane",
                    "aurora_agent_storage","tests.offline_chat_")) and getattr(m,"__file__",None)
        }
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chats",type=int,default=2)
    parser.add_argument("--revisions",type=int,default=0)
    parser.add_argument("--chars",type=int,default=1024)
    parser.add_argument("--depth",type=int,default=0)
    parser.add_argument("--observe",action="store_true")
    parser.add_argument("--report",type=Path,required=True)
    options = parser.parse_args()
    with options.report.open("x",encoding="utf8") as output:
        result = run(options.chats, options.revisions, options.chars,
                     observe=options.observe, depth=options.depth)
        json.dump(result,output,indent=2)
    sys.exit(0 if result["verified"] and result["scratch_removed"] else 1)
