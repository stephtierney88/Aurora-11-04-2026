"""Bounded synthetic Request inclusion refresh inspection; no runtime or mutations."""
import argparse
import json
from pathlib import Path
import sys
import time
import tkinter as tk
from types import MethodType

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from aurora2_control_panel import AuroraControlPanel
from test_inclusion_refresh import inclusion_fixture


def run():
    root=tk.Tk();root.withdraw();AuroraControlPanel._build_styles(root)
    root._scroll_ancestor=MethodType(AuroraControlPanel._scroll_ancestor,root)
    root.bind_all('<MouseWheel>',MethodType(AuroraControlPanel._on_main_mousewheel,root),add='+')
    errors=[];root.report_callback_exception=lambda *args:errors.append(str(args))
    parent,d=inclusion_fixture(root);d.geometry('480x420+80+70')
    d.title('Aurora — Inclusion refresh · synthetic181')
    pulses=[];started=time.monotonic();callback=None
    def pulse():
        nonlocal callback
        if d.closed:return
        before=list(d.detail.text.yview());before_top=d.detail.text.index('@0,0');count=len(pulses)+1
        root.state_cache['timestamp']=f'Synthetic export {count:03d}'
        d.refresh();root.update_idletasks()
        record=dict(seconds=round(time.monotonic()-started,2),before=before,after=list(d.detail.text.yview()),
            before_top=before_top,after_top=d.detail.text.index('@0,0'),
            pending=d.pending,prepared=d.prepared,mode=d.detail.mode.get())
        pulses.append(record);print(json.dumps(dict(pulse=record)),flush=True)
        callback=root.after(6000,pulse)
    d.bind('<Destroy>',lambda e:root.quit() if e.widget is d else None,add='+')
    callback=root.after(6000,pulse);deadline=root.after(120000,root.quit)
    try:
        print('synthetic181 ready; 120-second deadline',flush=True);root.mainloop()
        return dict(status='closed',pulses=pulses,callback_errors=errors,provider_calls=0,
            aurora_native_calls=0,mutation_submissions=0)
    finally:
        if callback:root.after_cancel(callback)
        root.after_cancel(deadline)
        if not d.closed:d.destroy()
        parent.destroy();root.destroy()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    args.output.write_text(json.dumps(run(),indent=2),encoding='utf-8')
