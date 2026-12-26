"""Focused hidden Tk transcript checks, synthetic archives only, no provider/runtime."""
import json
from pathlib import Path
import sys
import tempfile
import time
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from aurora_transcript_panel import TranscriptBrowser
from offline_panel_smoke import check_transcript_browser


def run():
    root=tk.Tk();root.withdraw();errors=[];root.report_callback_exception=lambda *args:errors.append(str(args))
    panel=ttk.Frame(root);panel.app=root;panel.transcript_dialog=lambda:TranscriptBrowser.open(panel)
    app=SimpleNamespace(switchboard=SimpleNamespace(summary_panel=panel))
    def pump(seconds=.01):
        end=time.monotonic()+seconds
        while time.monotonic()<end:root.update();time.sleep(.005)
    def until(predicate,label):
        end=time.monotonic()+12
        while not predicate() and time.monotonic()<end:pump()
        assert predicate(),label
        assert not errors,errors
    try:
        with tempfile.TemporaryDirectory(prefix='.aurora-transcript-panel-',dir=ROOT) as folder:
            work=Path(folder)
            # Withdrawn top levels never enter the visible/native acceptance lane.
            with patch.object(tk.Toplevel,'deiconify',lambda self:None),patch.object(tk.Toplevel,'lift',lambda self:None):
                proof=check_transcript_browser(app,work,pump,until)
            proof.update(status='passed',callback_errors=errors,fixture_path=str(work),hidden_tk=True)
        proof['fixture_removed']=not work.exists();return proof
    finally:root.destroy()


if __name__=='__main__':print(json.dumps(run(),indent=2))
