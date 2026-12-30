"""Visible, supervised Windows display check against one disposable receiver.

Run in a dedicated process with a new report path and attached JSON-line input.
No self-generated clicks, full-screen capture, external application access,
provider, network or audio recording. Only one guarded color match is sampled.
"""
import argparse
import ctypes
from ctypes import wintypes as wt
import json
import os
from pathlib import Path
import sys
import time
import tkinter as tk

import psutil

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from aurora_avatar_markup_view import _Windows, _primary_rect
from aurora_buddy_direct import DirectWindow
from aurora_buddy_bubble import rounded

GOLD='#ffd55d'
BLUE='#1669bc'


class Receiver:
    def __init__(self, root, app, report):
        self.app, self.report = app, report
        self.start = time.monotonic()
        self.win = tk.Toplevel(root)
        self.win.title("Aurora  ·  Lantern night test card")
        self.win.withdraw()
        self.api = _Windows()
        self.user = self.api.user
        self.user.WindowFromPoint.argtypes=(wt.POINT,)
        self.user.WindowFromPoint.restype=wt.HWND
        self.user.GetDC.argtypes=(wt.HWND,)
        self.user.GetDC.restype=wt.HDC
        self.user.ReleaseDC.argtypes=(wt.HWND,wt.HDC)
        self.user.ReleaseDC.restype=ctypes.c_int
        self.gdi = ctypes.WinDLL('gdi32',use_last_error=True)
        self.gdi.GetPixel.argtypes=(wt.HDC,ctypes.c_int,ctypes.c_int)
        self.gdi.GetPixel.restype=wt.DWORD
        self.user.LogicalToPhysicalPointForPerMonitorDPI.argtypes=(wt.HWND,ctypes.POINTER(wt.POINT))
        self.user.LogicalToPhysicalPointForPerMonitorDPI.restype=wt.BOOL
        self.user.SetThreadDpiAwarenessContext.argtypes=(ctypes.c_void_p,)
        self.user.SetThreadDpiAwarenessContext.restype=ctypes.c_void_p
        for name,result,args in (
                ('CreateCompatibleDC',wt.HDC,(wt.HDC,)),
                ('CreateCompatibleBitmap',wt.HANDLE,(wt.HDC,ctypes.c_int,ctypes.c_int)),
                ('SelectObject',wt.HANDLE,(wt.HDC,wt.HANDLE)),
                ('DeleteObject',wt.BOOL,(wt.HANDLE,)),
                ('DeleteDC',wt.BOOL,(wt.HDC,)),
                ('BitBlt',wt.BOOL,(wt.HDC,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,
                                    wt.HDC,ctypes.c_int,ctypes.c_int,wt.DWORD))):
            fn=getattr(self.gdi,name)
            fn.argtypes,fn.restype=args,result
        self.screen=_primary_rect(app,self.api.displays())
        x,y,right,bottom=self.screen
        w,h=right-x,bottom-y
        if (x,y)!=(0,0) or w<1120 or h<640:
            raise RuntimeError('Use a primary screen with 1120 by 640 logical pixels or more.')
        report.update(primary=[w,h],display_count=len(self.api.displays()))
        width=min(680,w-604)
        self.win.geometry(f'{width}x368+{w-width-28}+{max(48,(h-368)//2)}')
        self.win.resizable(False,False)
        self.c=tk.Canvas(self.win,bg='#0b1628',highlightthickness=0,bd=0)
        self.c.pack(fill='both',expand=True)
        self.win.protocol('WM_DELETE_WINDOW',app.close)
        self.win.bind('<Escape>',self.escape)
        self.c.bind('<ButtonPress-1>',self.click)
        self.w=width
        self.y=199
        self.x=round(width*.72)
        self.status='No clicks received'
        self.layout()
        self.win.deiconify()
        self.win.update_idletasks()
        self.wrapper=self.api.root(self.win)
        self.initial=None
        self.previous=None
        self.observed=False
        self.was_active=False
        self.timer=self.win.after(150,self.settle)
        self.win.bind('<Destroy>',self.destroy,add='+')

    def settle(self):
        """Let the Windows frame settle before binding the immutable test point."""
        self.timer=None
        rect=self.rect()
        valid=(self.win.winfo_ismapped() and rect[2]-rect[0]==self.w and rect[3]-rect[1]==368)
        if not valid or rect!=self.previous:
            if time.monotonic()-self.start>3:
                raise RuntimeError("No stable test surface")
            self.previous=rect
            self.timer=self.win.after(150,self.settle)
            return
        self.initial=rect
        self.report.update(target=self.normalized(), receiver_dpi=self.api.dpi(self.wrapper))
        self.app.io.reply('target',point=self.normalized(),logical_primary=self.report['primary'])
        self.check()

    def label(self,x,y,text,size=14,color='#e7efff',bold=False,anchor='w'):
        self.c.create_text(x,y,text=text,anchor=anchor,fill=color,
                           font=('Segoe UI',-size,'bold' if bold else 'normal'))

    def layout(self):
        self.c.delete('all')
        w=self.w
        self.label(28,28,'A U R O R A    /    I N P U T   C H E C K',12,'#72dfc3',True)
        self.label(28,69,'Lantern night',32,bold=True)
        self.label(29,109,'Test the blue button through the gold line.',16,'#b3c6e0')
        for x,title,color in ((round(w*.28),'Preview','#243858'),(self.x,'Review',BLUE)):
            rounded(self.c,x-99,self.y-51,198,102,16,fill=color,outline='')
            self.label(x,self.y-17,title,21,bold=True,anchor='center')
            self.label(x,self.y+23,'Local target',12,'#d2e7ff',anchor='center')
        self.c.create_line(29,276,w-30,276,fill='#334762')
        self.label(30,303,self.status,16,'#70f4d4',True)
        self.label(30,338,'Escape hides the layer. Exit closes this practice session.',13,'#a6b9d6')

    def rect(self):
        return self.api.client_rect(self.c.winfo_id())

    def normalized(self):
        a,b,_,_=self.initial
        _,_,w,h=self.screen
        return [round((a+self.x)*1000/w),round((b+self.y)*1000/h)]

    def _sample(self,point,canvas):
        """A one-pixel snapshot including layered windows. Restore this thread before touching Tk."""
        previous=self.user.SetThreadDpiAwarenessContext(-4)
        if not previous:return None
        dc=target=pixel=old=None
        gdi=self.gdi
        try:
            if self.user.WindowFromPoint(point)!=canvas:return None
            dc=self.user.GetDC(None)
            if not dc:return None
            target=gdi.CreateCompatibleDC(dc)
            if not target:return None
            pixel=gdi.CreateCompatibleBitmap(dc,1,1)
            if not pixel:return None
            old=gdi.SelectObject(target,pixel)
            if not old:return None
            if not gdi.BitBlt(target,0,0,1,1,dc,point.x,point.y,0x40CC0020):return None
            if self.user.WindowFromPoint(point)!=canvas:return None
            return gdi.GetPixel(target,0,0)
        finally:
            if old:gdi.SelectObject(target,old)
            if pixel:gdi.DeleteObject(pixel)
            if target:gdi.DeleteDC(target)
            if dc:self.user.ReleaseDC(None,dc)
            if not self.user.SetThreadDpiAwarenessContext(previous):
                raise RuntimeError('Display context was not restored')

    def match(self, color,dx=0,dy=0):
        """Only read a test point while the OS still targets this owned canvas."""
        if not self.win.winfo_ismapped() or self.rect()!=self.initial:
            return None
        if abs(dx)>44 or abs(dy)>3:return None
        x,y=self.initial[0]+self.x+dx,self.initial[1]+self.y+dy
        hwnd=self.user.WindowFromPoint(wt.POINT(x,y))
        if not hwnd or self.api.owner(hwnd)!=os.getpid() or hwnd!=self.c.winfo_id():
            return None
        point=wt.POINT(x,y)
        if not self.user.LogicalToPhysicalPointForPerMonitorDPI(hwnd,ctypes.byref(point)):return None
        rgb=self._sample(point,hwnd)
        if rgb is None:return None
        self.report['pixel_scale']=round(point.x/x,3)
        expected=bytes.fromhex(color[1:])
        return rgb!=0xffffffff and all(abs((rgb>>(8*i)&255)-v)<=12 for i,v in enumerate(expected))

    def escape(self,_):
        self.app.hide()
        self.status='Stopped  ·  layer hidden'
        self.layout()
        self.report['escape']=True
        return 'break'

    def click(self,event):
        if self.initial is None:return
        if (abs(event.x-self.x)>90 or abs(event.y-self.y)>48):return
        pad=self.app._markup_window
        layer=bool(pad and pad.layer)
        if layer:pad.layer.verify()
        # A pass requires both a real button event and a color match under the cursor.
        at_center=abs(event.x-self.x)<=44 and abs(event.y-self.y)<=3
        center=self.match(GOLD if layer else BLUE,event.x-self.x,event.y-self.y)
        check=dict(projected=layer,receiver_owned=self.api.owner(self.wrapper)==os.getpid(),
                   matching_color=center,central_click=at_center,
                   under_ink=bool(layer and at_center and center and self.observed))
        self.report['clicks'].append(check)
        self.status='Received through projected ink' if check['under_ink'] else 'Local button received the click'
        self.layout()
        self.app.io.reply('click',**check)

    def check(self):
        self.timer=None
        if self.app.closed:return
        pad=self.app._markup_window
        active=bool(pad and pad.layer)
        if not self.was_active and active:
            self.report['projected']=True
            self.report['layer_dpi']=pad.layer.dpi
            self.app.io.reply('layer_ready',target=self.normalized())
        if self.was_active and not active:
            self.report['hide_verified']=bool(not self.app.preview.suggestions and not self.app.preview.listening)
        if active:
            self.report['layer_samples']+=1
            if self.match(GOLD):
                self.report['ink_samples']+=1
                if not self.observed:self.app.io.reply('gold_visible',target=self.normalized())
                self.observed=True
        elif self.match(BLUE):
            if not self.report['blue_samples']:
                self.app.io.reply('baseline_verified',scale=self.report['pixel_scale'])
            self.report['blue_samples']+=1
        if self.rect()!=self.initial:
            self.app.hide()
            self.report['moved']=True
            self.status='Target moved. Close this test and recheck position.'
            self.layout()
            return
        self.was_active=active
        self.timer=self.win.after(140,self.check)

    def destroy(self,event):
        if event.widget is self.win and self.timer is not None:
            self.win.after_cancel(self.timer)
            self.timer=None


def run(path,seconds):
    if os.name!='nt' or not 25<=seconds<=360:raise ValueError('Choose a short Windows fixture.')
    if path.exists() or path.suffix.lower()!='.json':raise ValueError('Choose a new JSON report.')
    proc=psutil.Process()
    report=dict(pid=proc.pid,created=proc.create_time(),clicks=[],ink_samples=0,blue_samples=0,
                layer_samples=0,projected=False,escape=False,moved=False,hide_verified=False,
                screen_images_saved=0,provider_requests=0)
    with path.open('x',encoding='utf8',newline='\n')as fp:
        root=tk.Tk()
        root.withdraw()
        app=None
        errors=[]
        def failure(kind,err,_):
            errors.append(kind.__name__)
            if app and not app.closed:app.close()
        root.report_callback_exception=failure
        try:
            src=sys.stdin.buffer
            dst=sys.stdout.buffer
            app=DirectWindow(root,seconds,'Cinder owl',getattr(src,'raw',src),getattr(dst,'raw',dst),continuous=True)
            app.geometry('+16+32')
            app.toggle_fold()
            root.update_idletasks()
            pad=app.markup()
            pad.toggle_size()
            pad.geometry('500x86+16+245')
            root.update_idletasks()
            card=Receiver(root,app,report)
            root.update_idletasks()
            root.mainloop()
        finally:
            if app and not app.closed:app.close()
            if app:
                report.update(max_tick_ms=round(app.worst_tick*1000),ticks=app.ticks,
                              screen_released=bool(not app.visual._release and not app.lease._release),
                              exit_reason=app.outcome,delivery_count=app.link.delivered,dropped=app.link.dropped)
            try:root.destroy()
            except tk.TclError:pass
            report['errors']=errors
            json.dump(report,fp,indent=2)
            fp.write('\n')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report',required=True,type=Path)
    parser.add_argument('--seconds',default=180,type=int)
    args=parser.parse_args()
    run(args.report,args.seconds)
