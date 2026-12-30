"""Local single-canvas paint timings. No screen layer, input, capture or provider."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import time
import tkinter as tk

from aurora_avatar_markup import MarkupBoard
from aurora_avatar_markup_view import paint
from aurora_avatar_pixel_owl import sprite


def sample(root, count, points):
    canvas=tk.Canvas(root,bg="#102030",bd=0,highlightthickness=0)
    canvas.pack(fill="both",expand=True)
    root.update_idletasks()
    clock=[1.0]
    board=MarkupBoard(clock=lambda:clock[0])
    board.character="Cinder owl"
    board.show_character(True)
    try:
        for index in range(count):
            coords=tuple(v for k in range(points) for v in (
                int(k/points*960)+20,20+(index*9+round(math.sin(.08*k)*7+index*2))%950))
            board.draw("pen",coords)
        first=None
        frames=[]
        for frame in range(9):
            clock[0]=1.+frame/6+.0001
            before=time.process_time()
            start=time.perf_counter()
            paint(canvas,board)
            submitted=time.perf_counter()
            root.update_idletasks()
            complete=time.perf_counter()
            values=[round((submitted-start)*1000,3),round((complete-start)*1000,3),
                    round((time.process_time()-before)*1000,3)]
            if frame:
                frames.append(values)
            else:
                first=values
            if not canvas.find_withtag("cinder") or len(board.ink)!=count:
                raise AssertionError("Missing character or changed ink.")
        return dict(pen_strokes=count,points_per_stroke=points,first=first,frames=frames,
                    canvas_items=len(canvas.find_all()),size=[canvas.winfo_width(),canvas.winfo_height()])
    finally:
        board.close()
        canvas.destroy()


def run():
    root=tk.Tk()
    try:
        root.withdraw()
        root.attributes("-alpha",0.)
        root.geometry("980x560+0+0")
        root.deiconify()
        root.update()
        samples=[sample(root,count,points) for count,points in ((0,0),(12,32),(48,128),(96,512))]
        hashes={fn.__module__:hashlib.sha256(Path(sys.modules[fn.__module__].__file__).read_bytes()).hexdigest()
                for fn in (paint,sprite)}
        return dict(schema="aurora.offline-markup-paint.v1",pid=os.getpid(),python=sys.version.split()[0],
                    tk=root.tk.call("info","patchlevel"),fields=["submit_ms","through_tk_idle_ms","cpu_ms"],
                    samples=samples,source_sha256=hashes)
    finally:
        root.destroy()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report",required=True,type=Path)
    args=parser.parse_args()
    with args.report.open("x",encoding="utf-8") as output:
        report=run()
        json.dump(report,output)


if __name__=="__main__":
    main()
