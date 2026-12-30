"""Bounded visible fixture: selected file read only; never starts Aurora runtime."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import tkinter as tk
from tkinter import ttk

from aurora_control_plane import control_plane_paths
from aurora_direct_panel import open_direct_tools
from tests.test_direct_contract import binding,request,wire
from tests.direct_process_lifecycle_fixture import identity


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--report',required=True);parser.add_argument('--width',type=int,choices=(520,860),default=860);args=parser.parse_args()
    report=Path(args.report).absolute()
    if report.exists() or not report.parent.is_dir():raise ValueError('New report path required.')
    temp=tempfile.TemporaryDirectory(prefix='aurora-direct-native-272-');root=Path(temp.name)
    record=dict(process=identity(),root=str(root),status='starting',provider_calls=0,native_backend_calls=0)
    def save():report.write_text(json.dumps(record,indent=2)+'\n',encoding='utf-8')
    save();gui=None;window=None;timer=None
    try:
        workspace=root/'workspace';workspace.mkdir();state=root/'receipts';state.mkdir()
        content=b'Aurora direct-tools fixture\nThis selected file was read through the direct file service.\nNo typing, provider call or runtime activation was used.\n'
        (workspace/'selected.txt').write_bytes(content)
        b=binding();b.update(workspace_root=str(workspace),executables=[dict(id='python',path=sys.executable)],capabilities=['read_file'])
        r=request();r['payload'].update(path='selected.txt',expected_sha256=hashlib.sha256(content).hexdigest(),limit=len(content))
        bp=root/'policy.json';rp=root/'request.json';bp.write_bytes(wire(b));rp.write_bytes(wire(r))
        gui=tk.Tk();gui.withdraw();window=open_direct_tools(gui)
        window.title('Aurora 272 · Synthetic direct tools');window.geometry(f'{args.width}x620+80+20')
        pane=window.pane
        for k,v in dict(binding=str(bp),request=str(rp),state_root=str(state)).items():pane.fields[k].set(v)
        def record_state():
            nonlocal timer
            if window.winfo_exists():
                record.update(status='open',geometry=window.geometry(),session_open=pane.active,
                              review_available=pane.reviewed is not None,has_result=pane.has_result,
                              message=pane.status.get(),view=pane.detail.mode.get())
                save();timer=gui.after(250,record_state)
        def stop():
            if timer is not None:gui.after_cancel(timer)
            if window.winfo_exists():window.destroy()
            gui.quit()
        window.protocol('WM_DELETE_WINDOW',stop);window.bind('<Escape>',lambda _e:stop())
        gui.after(240000,stop);record_state();gui.mainloop()
    finally:
        if window is not None:
            if window.winfo_exists():window.destroy()
            if hasattr(window.pane,'cleanup_future'):window.pane.cleanup_future.result(timeout=8)
        if gui is not None:gui.destroy()
        journal=control_plane_paths(root/'receipts')['mutation_log']
        record['journal_events']=[json.loads(line)['event'] for line in journal.read_text().splitlines()] if journal.exists() else []
        temp.cleanup();record.update(status='closed',root_removed=not root.exists());save()


if __name__=='__main__':main()
