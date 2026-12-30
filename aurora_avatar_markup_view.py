"""Pure Tk drawing plus an explicitly requested, click-through Windows projection."""
from __future__ import annotations

import ctypes
from dataclasses import replace
import math
import os
import tkinter as tk

from aurora_avatar_markup import ANIMATED_CHARACTERS, COLORS, COVERS
from aurora_avatar_cast import ROSTER, draw_cast
from aurora_avatar_effects import FPS, animated, paint_effect, particle_share
from aurora_avatar_ink import _paint_mark, _face, OUTLINE

KEY = "#010203"


def _release_frame(event):
    """Drop all retained presentation data when this canvas goes away."""
    event.widget._aurora_frame=None
    event.widget._aurora_card=None


def _sample_card(c, w, h, marks):
    """Only the operator pad can draw this synthetic backdrop. Store one image."""
    from PIL import ImageTk
    from aurora_avatar_raster import blur_patch, test_card
    blurs=tuple(m for m in marks if m.tool=="blur")
    key=(w,h,blurs)
    card=getattr(c,"_aurora_card",None)
    if card is None or card[0]!=key:
        sample=test_card(w,h)
        for m in blurs:
            region=blur_patch(sample,m)
            if region:
                at,patch=region
                sample.paste(patch,at)
        c._aurora_card=(key,ImageTk.PhotoImage(sample,master=c))
    c.create_image(0,0,anchor="nw",image=c._aurora_card[1],tags=("ink","test-card"))


def paint(c, board, *, guide=0, pending=None, sample=False, reaction=None):
    """Keep unchanged ink on the owned canvas. Recheck board expiry every frame."""
    w,h=max(1,c.winfo_width()),max(1,c.winfo_height())
    scale=max(.38,min(w/1280,h/720))
    marks=board.marks()
    now=board.clock()
    blink=board.reduced or int(now*2)%2==0
    phase=0 if board.reduced or board.character not in ANIMATED_CHARACTERS else int(now*6)%8
    avatar=(board.character,*board.character_frame((w,h)),phase) if board.visible else None
    if avatar and reaction and not board._suggested_face:
        avatar=(avatar[0],avatar[1],replace(avatar[2],face=reaction),avatar[3])
    fixed=(w,h,guide,marks,sample)
    effects=tuple(m for m in marks if animated(m))
    tick=int(now*FPS) if (effects or pending and animated(pending)) and not board.reduced else 0
    moving=(pending,blink if pending and pending.tool=="blink_line" else None,avatar,tick,board.reduced)
    if not hasattr(c,"_aurora_frame"):
        c.bind("<Destroy>",_release_frame,add="+")
    old_fixed,old_moving,old_blink=getattr(c,"_aurora_frame",None) or (None,None,None)
    # A partial Tk failure must force a complete redraw on the next attempt.
    c._aurora_frame=None
    if fixed!=old_fixed:
        c.delete("ink")
        if sample:
            _sample_card(c,w,h,marks)
        else:
            c._aurora_card=None
        if guide:
            for i in range(guide,1000,guide):
                c.create_line(i*w/1000,0,i*w/1000,h,fill="#283d5c",tags="ink")
                c.create_line(0,i*h/1000,w,i*h/1000,fill="#283d5c",tags="ink")
        for mark in marks:
            if animated(mark) or (sample and mark.tool=="blur"):
                continue
            if mark.tool in COVERS:
                _paint_mark(c,mark,w,h,scale,True,tags=("ink","operator-cover"))
            elif mark.tool=="blink_line":
                # Keep both phases in the same stacking position.
                _paint_mark(c,mark,w,h,scale,True,tags=("ink","pulse-on"))
                _paint_mark(c,mark,w,h,scale,False,tags=("ink","pulse-off"))
            else:
                _paint_mark(c,mark,w,h,scale,True)
        old_moving=old_blink=None
    if blink!=old_blink and any(m.tool=="blink_line" for m in marks):
        c.itemconfigure("pulse-on",state="normal" if blink else "hidden")
        c.itemconfigure("pulse-off",state="hidden" if blink else "normal")
    if moving!=old_moving:
        c.delete("foreground")
        budget=particle_share((*effects,pending) if pending else effects)
        for effect in effects:
            if effect.effect:
                paint_effect(c,effect,w,h,scale,now,board.reduced,COLORS.get(effect.color,effect.color),
                             ("ink","foreground","effect"),budget=budget)
            else:
                _paint_mark(c,effect,w,h,scale,blink,tags=("ink","foreground","effect"),
                            now=None if board.reduced else now)
        if pending is not None and pending.effect:
            paint_effect(c,pending,w,h,scale,now,board.reduced,COLORS.get(pending.color,pending.color),
                         ("ink","foreground"),budget=budget)
        elif pending is not None:
            _paint_mark(c,pending,w,h,scale,blink,tags=("ink","foreground"))
        if avatar:
            character,(x,y),pose,phase=avatar
            if character=="Cinder owl":
                from aurora_avatar_pixel_owl import draw_owl
                draw_owl(c,x*w/1000,y*h/1000,scale,pose,phase)
            elif character in ROSTER:
                draw_cast(c,x*w/1000,y*h/1000,scale,character,pose,phase)
            else:
                _face(c,x*w/1000,y*h/1000,45*scale,character,pose)
        if (pending is not None or avatar or effects) and any(
                m.tool in COVERS and not (sample and m.tool=="blur") for m in marks):
            c.tag_lower("foreground","operator-cover")
    c._aurora_frame=(fixed,moving,blink)


# GWL_EXSTYLE. The surface must pass all pointer input to underlying windows,
# including input over colored pixels. Only the exact owned wrapper may be changed.
REQUIRED = 0x00080000 | 0x00000020 | 0x08000000 | 0x00000080
KEY_REF = 0x030201  # Win32 COLORREF for KEY (0x00bbggrr).


def _primary_rect(owner, displays):
    """Use one virtual-screen coordinate space. Never guess a DPI multiplier."""
    primary=[rect for _,is_primary,rect in displays if is_primary]
    width,height=owner.winfo_screenwidth(),owner.winfo_screenheight()
    if width<1 or height<1 or primary!=[(0,0,width,height)]:
        raise OSError("Windows and the drawing pad disagree about the primary screen.")
    return primary[0]


def _configure_owned(wrapper, parent, api, pid):
    """Check native ownership and apply layered, transparent, no-activate and tool flags."""
    if not wrapper or not parent or wrapper==parent or api.owner(wrapper)!=pid or api.owner(parent)!=pid:
        raise OSError("The markup surface could not be identified.")
    api.set_style(wrapper,api.style(wrapper)|REQUIRED)
    if api.style(wrapper)&REQUIRED!=REQUIRED:
        raise OSError("Click-through could not be established.")
    api.key(wrapper)


class _Windows:
    def __init__(self):
        from ctypes import wintypes as w
        self.user=ctypes.WinDLL("user32",use_last_error=True)

        class MonitorInfo(ctypes.Structure):
            _fields_=[("size",w.DWORD),("bounds",w.RECT),("work",w.RECT),("flags",w.DWORD)]

        self.info_type=MonitorInfo
        self.callback_type=ctypes.WINFUNCTYPE(w.BOOL,w.HMONITOR,w.HDC,ctypes.POINTER(w.RECT),w.LPARAM)
        self.get_dpi=getattr(self.user,"GetDpiForWindow",None)
        if self.get_dpi is not None:
            self.get_dpi.argtypes,self.get_dpi.restype=[w.HWND],w.UINT
        for name,arguments,result in (
            ("EnumDisplayMonitors",(w.HDC,ctypes.POINTER(w.RECT),self.callback_type,w.LPARAM),w.BOOL),
            ("GetMonitorInfoW",(w.HMONITOR,ctypes.POINTER(MonitorInfo)),w.BOOL),
            ("GetClientRect",(w.HWND,ctypes.POINTER(w.RECT)),w.BOOL),
            ("ClientToScreen",(w.HWND,ctypes.POINTER(w.POINT)),w.BOOL),
            ("GetLayeredWindowAttributes",(w.HWND,ctypes.POINTER(w.DWORD),ctypes.POINTER(w.BYTE),ctypes.POINTER(w.DWORD)),w.BOOL),
            ("GetAncestor",(w.HWND,w.UINT),w.HWND),
            ("GetWindowThreadProcessId",(w.HWND,ctypes.POINTER(w.DWORD)),w.DWORD),
            ("GetWindowLongW",(w.HWND,ctypes.c_int),w.LONG),
            ("SetWindowLongW",(w.HWND,ctypes.c_int,w.LONG),w.LONG),
            ("SetLayeredWindowAttributes",(w.HWND,w.DWORD,w.BYTE,w.DWORD),w.BOOL)):
            fn=getattr(self.user,name)
            fn.argtypes,fn.restype=arguments,result

    def root(self, window):
        return self.user.GetAncestor(window.winfo_id(),2)

    def owner(self, handle):
        pid=ctypes.c_ulong()
        self.user.GetWindowThreadProcessId(handle,ctypes.byref(pid))
        return pid.value

    def style(self, handle):
        return self.user.GetWindowLongW(handle,-20)

    def set_style(self, handle, flags):
        ctypes.set_last_error(0)
        if not self.user.SetWindowLongW(handle,-20,flags) and ctypes.get_last_error():
            raise ctypes.WinError(ctypes.get_last_error())

    def key(self, handle):
        # COLORREF 0x00bbggrr matching KEY. All other pixels remain visible.
        if not self.user.SetLayeredWindowAttributes(handle,KEY_REF,255,1):
            raise ctypes.WinError(ctypes.get_last_error())

    def keyed(self, handle):
        """Verify both the transparent background and unattenuated cover pixels."""
        key,alpha,flags=ctypes.c_ulong(),ctypes.c_ubyte(),ctypes.c_ulong()
        ok=self.user.GetLayeredWindowAttributes(handle,ctypes.byref(key),ctypes.byref(alpha),ctypes.byref(flags))
        return bool(ok and key.value==KEY_REF and flags.value & 1
                    and (not flags.value & 2 or alpha.value==255))

    def dpi(self, handle):
        if self.get_dpi is None:
            return None
        value=self.get_dpi(handle)
        if not value:
            raise OSError("The overlay scale is unavailable.")
        return value

    def client_rect(self, handle):
        from ctypes import wintypes as w
        origin,bounds=w.POINT(),w.RECT()
        if (not self.user.GetClientRect(handle,ctypes.byref(bounds))
                or not self.user.ClientToScreen(handle,ctypes.byref(origin))):
            raise OSError("The overlay position is unavailable.")
        return origin.x,origin.y,origin.x+bounds.right,origin.y+bounds.bottom

    def displays(self):
        """Read monitor identities and bounds only. No device context or pixels."""
        rows=[]
        @self.callback_type
        def visit(handle,dc,rect,data):
            info=self.info_type()
            info.size=ctypes.sizeof(info)
            if not self.user.GetMonitorInfoW(handle,ctypes.byref(info)):
                return False
            r=info.bounds
            if not handle or r.left>=r.right or r.top>=r.bottom:
                return False
            rows.append((handle,bool(info.flags & 1),(r.left,r.top,r.right,r.bottom)))
            return True
        if not self.user.EnumDisplayMonitors(None,None,visit,0) or not rows:
            raise OSError("The current display layout is unavailable.")
        return tuple(sorted(rows))


class ScreenLayer:
    """Optional primary-monitor projection. No hooks or global hotkeys."""
    def __init__(self, owner):
        if os.name!="nt":
            raise OSError("Screen projection currently requires Windows. The preview remains available.")
        self.owner=owner
        self.api=_Windows()
        self.displays=self.api.displays()
        self.rect=_primary_rect(owner,self.displays)
        left,y,right,bottom=self.rect
        self.window = top = tk.Toplevel(owner)
        try:
            top.withdraw()
            top.overrideredirect(True)
            top.geometry(f"{right-left}x{bottom-y}+{left}+{y}")
            top.configure(bg=KEY)
            top.attributes("-transparentcolor",KEY)
            top.attributes("-topmost",True)
            self.canvas=tk.Canvas(top,bg=KEY,bd=0,highlightthickness=0,takefocus=False)
            # Pack initially reports 1×1 while the native wrapper is already full
            # size on Windows. Place at the exact checked bounds before mapping.
            self.canvas.place(x=0,y=0,width=right-left,height=bottom-y)
            top.update_idletasks()
            self.wrapper=self.api.root(top)
            self.controller=self.api.root(owner)
            _configure_owned(self.wrapper,self.controller,self.api,os.getpid())
            if not self.api.keyed(self.wrapper):
                raise OSError("The transparent background could not be verified.")
            top.deiconify()
            top.update_idletasks()
            self.dpi=self.api.dpi(self.wrapper)
            self.verify()
            owner.lift()
        except BaseException:
            self.close()
            raise

    def verify(self):
        """Fail closed if the controller, projection or mapping has changed."""
        if (not self.owner.winfo_ismapped() or not self.window.winfo_ismapped()
                or self.api.root(self.owner)!=self.controller or self.api.owner(self.controller)!=os.getpid()
                or self.api.root(self.window)!=self.wrapper or self.api.root(self.canvas)!=self.wrapper
                or self.api.owner(self.wrapper)!=os.getpid()
                or self.api.style(self.wrapper)&REQUIRED!=REQUIRED or not self.api.keyed(self.wrapper)):
            raise OSError("The overlay lost its owner, transparency or click-through.")
        if (self.api.displays()!=self.displays or self.api.dpi(self.wrapper)!=self.dpi
                or _primary_rect(self.owner,self.displays)!=self.rect
                or self.api.client_rect(self.wrapper)!=self.rect
                or self.api.client_rect(self.canvas.winfo_id())!=self.rect
                or (self.canvas.winfo_width(),self.canvas.winfo_height())!=
                   (self.rect[2]-self.rect[0],self.rect[3]-self.rect[1])):
            raise OSError("The display layout or scale changed. Check the pad before showing it again.")

    def render(self, board):
        self.verify()
        paint(self.canvas,board)

    def close(self):
        if self.window.winfo_exists():
            try:
                self.window.withdraw()
            finally:
                self.window.destroy()
