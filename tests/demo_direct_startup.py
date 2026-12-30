"""Bounded visible startup-policy fixture; no runtime launch/provider/native backend."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
import tkinter as tk

from aurora_direct_startup_panel import open_runtime_direct_startup
from tests.test_direct_contract import binding,wire
from tests.direct_process_lifecycle_fixture import identity


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--report',required=True)
    parser.add_argument('--width',type=int,choices=(520,720),default=720);args=parser.parse_args()
    report=Path(args.report).absolute()
    if report.exists() or not report.parent.is_dir():raise ValueError('New report required.')
    temp=tempfile.TemporaryDirectory(prefix='aurora-startup-native-274-');root=Path(temp.name)
    record=dict(process=identity(),root=str(root),status='starting',runtime_launches=0,provider_calls=0,native_backend_calls=0,observations=[])
    def save():report.write_text(json.dumps(record,indent=2),encoding='utf-8')
    save();gui=None;window=None;timer=None
    try:
        workspace=root/'workspace';workspace.mkdir();state=root/'receipts';state.mkdir()
        b=binding();b.update(workspace_root=str(workspace),capabilities=['read_file'],executables=[])
        policy=root/'policy.json';policy.write_bytes(wire(b))
        gui=tk.Tk();gui.withdraw();gui.state_cache={};window=open_runtime_direct_startup(gui)
        window.title('Aurora 274 · Synthetic startup review');window.geometry(f'{args.width}x680+80+20')
        pane=window.pane;pane.fields['binding_path'].set(str(policy));pane.fields['state_root'].set(str(state))
        def sample():
            nonlocal timer
            if window.winfo_exists():
                observation=dict(geometry=window.geometry(),selected=getattr(gui,'_runtime_direct_startup',None) is not None,
                    review=pane.reviewed is not None,message=pane.status.get())
                if not record['observations'] or record['observations'][-1]!=observation:record['observations'].append(observation)
                record.update(status='open');save();timer=gui.after(300,sample)
        def stop():
            if timer is not None:gui.after_cancel(timer)
            if window.winfo_exists():window.destroy()
            gui.quit()
        window.protocol('WM_DELETE_WINDOW',stop);window.bind('<Escape>',lambda e:stop())
        gui.after(240000,stop);sample();gui.mainloop()
    finally:
        if window is not None:
            if window.winfo_exists():window.destroy()
            if window.pane.pending is not None and not window.pane.pending.cancelled():window.pane.pending.result(timeout=5)
        if gui is not None:gui.destroy()
        record['receipt_folder_files']=[p.name for p in (root/'receipts').iterdir()]
        temp.cleanup();record.update(status='closed',root_removed=not root.exists());save()


if __name__=='__main__':main()
