"""Measure hidden Tk canvases with the same simulated cues and idle painting."""
import argparse
import json
import os
from pathlib import Path
import statistics
import sys
import time
import tkinter as tk
from unittest.mock import patch

import psutil

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from aurora_avatar_markup import CueMailbox, MarkupBoard
import aurora_avatar_markup_view as view


def measure(canvas, count, bounded):
    now = 100.
    board=MarkupBoard(clock=lambda:now,wall=lambda:now)
    board.visible=True
    board.character="Cinder owl"
    mailbox=CueMailbox(clock=lambda:now)
    board.arm(mailbox.snapshot())
    try:
        for i in range(count):
            args=(120+i%4*210,140+190*(i//4),"spray","Rainbow",72,100,4,15)
            if i<8:
                board.stamp("cloud",args)
            else:
                now+=.01
                mailbox.offer([str(i),"cloud",*args])
        board.consume(mailbox.snapshot())
        assert len(board.marks())==count
        samples=[]
        canvas._aurora_frame=None
        with patch.object(view,"particle_share",view.particle_share if bounded else lambda _:320):
            for i in range(24):
                now+=1/12
                start=time.perf_counter()
                view.paint(canvas,board)
                canvas.update_idletasks()
                samples.append(round((time.perf_counter()-start)*1000,3))
        assert len(board.marks())==count
        return dict(pointers=count,shared_budget=bounded,items=len(canvas.find_all()),frames_ms=samples,
                    median_ms=round(statistics.median(samples),3),p95_ms=sorted(samples)[-2])
    finally:
        board.close()


def run(report):
    if report.exists():
        raise FileExistsError("Choose a new report.")
    root=tk.Tk()
    root.withdraw()
    root.attributes("-alpha",0.)
    try:
        c=tk.Canvas(root,width=980,height=560,bd=0,highlightthickness=0)
        c.pack()
        root.deiconify()
        root.update()
        results=[measure(c,n,limit) for n,limit in
                 ((1,True),(4,True),(16,False),(16,True),(16,True),(16,False))]
        record=dict(pid=os.getpid(),created=psutil.Process().create_time(),
                    size=[c.winfo_width(),c.winfo_height()],samples=results)
    finally:
        root.destroy()
    with report.open("x",encoding="utf8") as stream:
        json.dump(record,stream,indent=2)
    print([(x['pointers'],x['shared_budget'],x['items'],x['median_ms'],x['p95_ms']) for x in results])


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report",type=Path,required=True)
    run(parser.parse_args().report)
