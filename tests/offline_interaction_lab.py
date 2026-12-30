"""Exercise the actual panel menu and local scene with guarded, disposable state."""
import argparse
import json
import os
from pathlib import Path
import statistics
import sys
import time
from unittest.mock import patch


def worker(work, interactive):
    from offline_runtime_smoke import CONTRACT_IMPORT_GUARD
    os.chdir(work)
    sys.path.insert(0,str(work))
    exec(CONTRACT_IMPORT_GUARD,globals())
    import aurora2_control_panel as panel
    from aurora_avatar_scene_panel import InteractionLab
    app = panel.AuroraControlPanel()
    app.title("Aurora 394 · isolated interaction fixture")
    if not interactive:
        app.attributes("-alpha",0.)
    report = {"checks":[],"errors":[],"interactive":interactive}
    path = work/"lab-result.json"
    def save():
        path.write_text(json.dumps(report,indent=2),encoding="utf8")
    def check(label, result):
        if not result:
            raise AssertionError(label)
        report["checks"].append(label)
        save()
    def until(predicate, timeout, label):
        # Let Tk run its normal event loop. Sleeping in a polling loop quantizes
        # shorter frame intervals on Windows and distorts event-to-idle timing.
        import tkinter as tk
        end = time.perf_counter()+timeout
        done = tk.BooleanVar(app,False)
        failure = []
        pending = None
        def inspect():
            nonlocal pending
            pending = None
            try:
                if report["errors"]:
                    raise AssertionError(report["errors"][:1])
                if predicate():
                    done.set(True)
                elif time.perf_counter() >= end:
                    raise AssertionError("Timeout: "+label)
                else:
                    pending = app.after(15,inspect)
            except Exception as exc:
                failure.append(exc)
                done.set(True)
        try:
            pending = app.after_idle(inspect)
            app.wait_variable(done)
        finally:
            if pending is not None:
                app.after_cancel(pending)
        if failure:
            raise failure[0]
    app.report_callback_exception=lambda cls,err,tb:report["errors"].append(str(err))
    def open_lab(show=False):
        if show:
            menu.invoke(index)
            w = app._interaction_lab
            w.geometry("965x599+95+22")
            w.title("Landing practice · isolated practice window")
            w.lift()
        else:
            with patch.object(InteractionLab,"deiconify",lambda self:None):
                menu.invoke(index)
                w=app._interaction_lab
            w.attributes("-alpha",0.)
            w.geometry("965x599+95+22")
            w.deiconify()
        until(lambda:w.winfo_ismapped() and all(c.find_withtag("sky") for c in w.canvases.values()),
              15,"three painted views")
        return w
    try:
        app.refresh_now()
        menu = app.nametowidget(str(app.header_options_button["menu"]))
        entries = {menu.entrycget(i,"label"):i for i in range(menu.index("end")+1)
                   if menu.type(i)=="command"}
        check("Legacy preview and practice window both reachable",
              "Avatar preview… (local only)" in entries and "Interaction lab… (local only)" in entries)
        index = entries["Interaction lab… (local only)"]
        check("No practice window on startup",not getattr(app,"_interaction_lab",None))
        if interactive:
            w=open_lab(True)
            seen = set()
            report["phase"]="walkthrough"
            save()
            def walked():
                if w.closed:
                    return True
                if not w.lab.avatar.visible:
                    seen.add("hidden")
                if w.lab.elapsed>0:
                    seen.add("stepped")
                if w.lab.describe(w.lab.human)["operator_only"]:
                    seen.add("takeover")
                if sorted(seen)!=report.get("observed"):
                    report["observed"]=sorted(seen)
                    save()
                return False
            until(walked,360,"walkthrough Escape")
            app.attributes("-alpha",0.)
            check("Visible walkthrough ended with all role views retired",w.closed and not w.lab._views)
        report["phase"]="integrated"
        save()
        w = open_lab()
        epoch = w.lab.epoch
        menu.invoke(index)
        check("Repeated menu invocation reuses one epoch",app._interaction_lab is w and w.lab.epoch==epoch)
        report["canvases"]={role:[c.winfo_width(),c.winfo_height()] for role,c in w.canvases.items()}
        check("All three rendered at usable sizes",all(a>150 and b>100 for a,b in report["canvases"].values()))
        check("Idle scene has no timer",w.timer is None)
        samples,draw_ms,times,seen = [],[],[],set()
        draw=w._render_scene
        def timed():
            before=time.perf_counter()
            draw()
            draw_ms.append((time.perf_counter()-before)*1000)
            current=w.lab._last_fact
            if current and current.event_id not in seen and current.kind=="position":
                seen.add(current.event_id)
                def after_idle(at=current.observed):
                    times.append(time.perf_counter())
                    samples.append((times[-1]-at)*1000)
                app.after_idle(after_idle)
        w._render_scene=timed
        start=time.perf_counter()
        w.play.invoke()
        until(lambda:w.lab.phase=="landed",18,"local landing")
        seconds=time.perf_counter()-start
        check("Confirmed landing starts celebration",w.lab.project(w.lab.human)["gesture"]=="celebrate")
        until(lambda:w.timer is None,6,"gesture completion")
        check("Local clip releases all recurring work",w.lab.next_update(w.lab.human) is None and w.timer is None)
        del w._render_scene
        def summary(values):
            return dict(count=len(values),median_ms=round(statistics.median(values),3),
                        p95_ms=round(statistics.quantiles(values,n=20,method="inclusive")[18],3),
                        max_ms=round(max(values),3))
        check("Collected frame work and position to Tk idle latency",len(samples)>30 and len(draw_ms)>30)
        report["timing"]=dict(flight_seconds=round(seconds,3),target_hz=w.FPS,
            position_to_tk_idle=summary(samples),render=summary(draw_ms),
            interval=summary([(b-a)*1000 for a,b in zip(times,times[1:])]))
        counts=("peak","gaps","delivered","coalesced","dropped")
        report["listeners"]={r:{k:w.lab.describe(h)[k] for k in counts} for r,h in w.actors().items()}
        check("No ordered delivery gap",all(not d["gaps"] for d in report["listeners"].values()))
        w.tabs.select(w.editor)
        app.update()
        w.edit.race.invoke()
        check("One edit plus conflict",w.lab.revision==1 and len(w.receipts)==2 and "conflict" in w.receipts[0])
        w.edit.actor.set("Flight coach")
        w.edit.changed()
        w.edit.retry.invoke()
        check("Duplicate ID leaves revision unchanged",w.lab.revision==1 and "duplicate" in w.status.get())
        w.tabs.select(w.inspect)
        app.update()
        w.listeners["animator"].mute.invoke()
        check("Mute only selected listener",w.lab.describe(w.actors()["animator"])["muted"]
              and not w.lab.describe(w.actors()["coach"])["muted"])
        w.tabs.select(w.stage)
        app.update()
        w.play.invoke()
        until(lambda:w.lab.elapsed>.12,4,"new flight")
        w.take.invoke()
        check("Takeover cancels motion and role handles",w.timer is None and len(w.actors())==1)
        w.close()
        other = open_lab()
        check("Reopen is a fresh scene without actions or receipts",other.lab.epoch!=epoch and other.lab.revision==0
              and len(other.actors())==3 and other.timer is None and not other.receipts)
        other.play.invoke()
        until(lambda:other.lab.elapsed>.1,4,"close during motion")
        report["phase"]="closing"
        app.on_close()
        check("Panel shutdown retired the active scene",other.closed and other.timer is None
              and not other.lab._views and not other.layout_timer)
        report["phase"]="complete"
    finally:
        if not getattr(app,"_closing",False):
            app.on_close()
        save()


def run(path, interactive):
    from offline_temporary_reviewers import fixture
    with fixture(path) as f:
        f.start("practice")
        args=[str(Path(__file__).resolve()),"--worker",str(f.work)]
        if interactive:
            args.append("--interactive")
        panel=f.spawn("practice-panel",args)
        print(json.dumps({"panel_pid":panel.pid,"runtime_pid":f.process.pid,"fixture":str(f.work)}),flush=True)
        panel.wait(timeout=510 if interactive else 150)
        result=f.work/"lab-result.json"
        if result.exists():
            f.report["panel"]=json.loads(result.read_bytes())
            f.save()
        if panel.returncode:
            raise AssertionError((f.work/"practice-panel.log").read_text("utf8",errors="replace")[-1300:])
        f.check("Panel callbacks clean",not f.report["panel"]["errors"])
        f.check("Zero provider requests including synthetic",not f.packets())
        f.shutdown()


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--report",type=Path)
    p.add_argument("--interactive",action="store_true")
    p.add_argument("--worker",type=Path)
    a=p.parse_args()
    if a.worker:
        worker(a.worker,a.interactive)
    elif a.report:
        run(a.report,a.interactive)
    else:
        p.error("A fresh --report path is required.")
