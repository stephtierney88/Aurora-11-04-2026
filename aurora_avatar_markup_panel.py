"""Opt-in sketch pad and transparent projection. Only this controller accepts clicks."""
from __future__ import annotations

from dataclasses import replace
import math
import re
import tkinter as tk
from tkinter import ttk

from aurora_avatar_lab_controls import bar, button, choice, label
from aurora_avatar_markup import (ANIMATED_CHARACTERS, ARROWS, CHARACTERS, COLORS, CORNERS, COVERS, FACES, FRAMES, Ink, LOOKS, MOTIONS,
                                  MarkupBoard, POINTS, SHAPES, dragged, handles, pointer_ink, snap)
from aurora_avatar_effects import FPS, STYLES, animated
from aurora_avatar_guidance import Aim, placement
from aurora_avatar_motion import ACTIONS as MOTION_ACTIONS
from aurora_avatar_markup_view import ScreenLayer, paint
from aurora_buddy_feed import DisplayLease
from aurora_panel_layout import FocusViewport

TOOLS = {
    "Reticle":"reticle", "Arrow":"arrow", "Highlight":"highlight", "Pen":"pen", "Line":"line",
    "Blink line":"blink_line", "Underline":"underline", "2 corners":"brackets", "4 corners":"corners",
    "Box":"box", "Spotlight":"spotlight", "Pin":"pin", "Blackout":"blackout", "Whiteout":"whiteout",
    "Erase mark":"erase", "Move avatar":"avatar", "Glove":"glove", "Pointer":"pointer",
    "Aim ring":"scope", "Pulse":"pulse", "Color cloud":"cloud",
    "Highlighter":"highlighter", "Frost cover":"frost", "Ellipse":"ellipse", "Heart":"heart",
    "Select / move":"select", "Blur sample":"blur",
    "Single L":"corner", "Stick arrow":"stick_arrow", "Filled arrow":"filled_arrow",
    "Curve arrow":"arc_arrow", "Both ends":"double_arrow", "Dash arrow":"dash_arrow",
    "Smart arrow":"smart_arrow",
}
LAYER_CHECK_MS = 250
EXAMPLES = ("look_right","look_upright","look(30)","point(315)","face_set(happy)","face_set(surprised)",
            "face_set(wink)","face_set(confused)","face_set(love)","face_set(goofy)","reticle(500,500)","corners(250,300,750,700)",
            "glove(630,410,stick,Sky,54,80,4,25)", "glove(370,285,wave)",
            "pointer(490,230,wand)", "pulse(760,380,beacon)", "scope(690,380,orbit)",
            "pulse(460,420,dot)", "pulse(260,510,trail,Sky,44,80,3,0,780,250)",
            "pulse(190,480,comet,Rainbow,50,90,3,0,850,370)",
            "pulse(270,520,arc,Gold,42,85,3,-100,730,520)",
            "pulse(340,480,sweep,Mint,40,80,3,90,660,480)",
            "cloud(220,560,fireflies,Violet,74,80,4,0,810,540)",
            "move(nod)", "move(bob)", "move(hop)", "move(jostle)", "move(glide,630,410,800)",
            "move(swoop,740,430,1200,-55,8,7)", "move(hover,7,8,2,7,3000)",
            "look_at(500,480)", "point_at(500,480)", "move(orbit,500,480,140,2400)",
            "move(triangle,500,480,140,2400)", "move(figure8,500,480,140,2400)",
            "stop_motion", "release_gaze", "heart(380,280,620,660)",
            "smart_arrow(810,530)", "smart_arrow(rect,684,390,934,682,auto,16,114,Gold,5)",
            "corner(260,240,0,64)", "corner(720,630,180,48)",
            "stick_arrow(200,800,450,320,Sky,4)", "filled_arrow(860,150,690,350,Mint,5)")


class MarkupWindow(tk.Toplevel):
    """The desk projection is opt-in. Controls always live on a separate owned window."""
    def __init__(self, host, *, layer_factory=ScreenLayer, shared_board=None, shared_lease=None):
        if (shared_board is None)!=(shared_lease is None):
            raise ValueError("Share a visual board and its lease together.")
        super().__init__(host)
        self.withdraw()
        self.transient(host.winfo_toplevel())
        self.title("Aurora · Markup and characters")
        self.host = host
        self.factory = layer_factory
        self.shared = shared_board is not None
        self.board = shared_board if self.shared else MarkupBoard()
        self.visual_lease = shared_lease if self.shared else DisplayLease("visual")
        self.layer_lease = DisplayLease("projection")
        self.layer = self.timer = self.resize_id = None
        self._opening = self._safety_columns = None
        self._projection_lost = False
        self.closed = self.compact = False
        self.pending = self.stroke = None
        self._normal = f"{min(830,self.winfo_screenwidth()-72)}x{min(720,self.winfo_screenheight()-100)}"
        self.geometry(self._normal)
        self.minsize(420,460)
        self.status = tk.StringVar(self,"Preview only. Draw here, then choose Show overlay to project onto the primary screen.")
        self.coords = tk.StringVar(self,"0–1000  ·  top left is 0, 0")
        self.mode = tk.StringVar(self,"Reticle")
        self.color = tk.StringVar(self,"Mint")
        self.width = tk.StringVar(self,"4")
        self.grid_step = tk.StringVar(self,"Off")
        self.style_name = tk.StringVar(self,"stick")
        self.size = tk.StringVar(self,"48")
        self.intensity = tk.StringVar(self,"72")
        self.rate = tk.StringVar(self,"4")
        self.angle = tk.StringVar(self,"0")
        self.corner_angle = tk.StringVar(self,"0")
        self.length = tk.StringVar(self,"48")
        self.padding = tk.StringVar(self,"12")
        self.motion = tk.StringVar(self,"still")
        self.tinted = tk.BooleanVar(self,False)
        self.rainbow = tk.BooleanVar(self,False)
        self.sample = tk.BooleanVar(self,False)
        self.selection = None
        self.fill = tk.StringVar(self,"Mint")
        self.opacity = tk.StringVar(self,"25")
        self.outline = tk.BooleanVar(self,True)
        self.character = tk.StringVar(self,self.board.character)
        self.face = tk.StringVar(self,FACES[0])
        self.gaze = tk.StringVar(self,"right")
        self.example = tk.StringVar(self,"look_upright")
        self.cues = tk.BooleanVar(self,self.board.listening)
        self.show_face = tk.BooleanVar(self,self.board.visible)
        self.reduced = tk.BooleanVar(self,self.board.reduced)
        self.feed_note = tk.StringVar(self,"AI cues off. Only you can show the layer, erase your ink or add a cover.")
        self.wrap = ttk.Frame(self,padding=10)
        self.wrap.pack(fill="both",expand=True)
        self.safety=ttk.Frame(self.wrap)
        self.safety.pack(fill="x")
        self.safety.columnconfigure(0,weight=1)
        self.badge=ttk.Label(self.safety,text="Preview",style="CompactHeader.TLabel")
        self.show_button=ttk.Button(self.safety,text="Show overlay",command=self.show,style="Accent.TButton")
        self.fold=ttk.Button(self.safety,text="Compact",command=self.toggle_size)
        self.hide_button=ttk.Button(self.safety,text="Hide overlay",command=self.hide)
        self.safety.bind("<Configure>",self._fit_safety,add="+")
        self.full = ttk.Frame(self.wrap)
        self.full.pack(fill="both",expand=True)
        label(self.full,textvariable=self.status)
        self.tabs = ttk.Notebook(self.full)
        self.tabs.pack(fill="both",expand=True)
        self.page = FocusViewport(self.tabs,padding=8)
        self.pets = FocusViewport(self.tabs,padding=8)
        self.tabs.add(self.page,text="Draw")
        self.tabs.add(self.pets,text="Character & AI")
        self._build_pad(self.page.inner)
        self._build_character(self.pets.inner)
        self.bind("<Escape>",self.escape)
        self.bind("<Control-z>",self._undo_key)
        self.bind("<Destroy>",self._destroyed,add="+")
        self.bind("<Unmap>",self._unmapped,add="+")
        self.bind("<Map>",lambda e:self._defer() if e.widget is self else None,add="+")
        self.protocol("WM_DELETE_WINDOW",self.close)
        self.tabs.bind("<<NotebookTabChanged>>",self._tab)
        self.deiconify()
        self.render()

    def _build_pad(self, page):
        row=bar(page)
        self.tool_choice=choice(row,self.mode,TOOLS,13,self.tool_changed)
        choice(row,self.color,COLORS,8)
        row.add(ttk.Label(row,text="Width"))
        choice(row,self.width,("2","3","4","6","8","12","16"),3)
        row.add(ttk.Label(row,text="Snap"))
        self.snap_choice=choice(row,self.grid_step,("Off","10","25","50","100"),4,self.render)
        self.undo_button=button(row,"Undo",self.undo)
        self.clear_button=button(row,"Clear layer",self.clear)
        self.sample_button=row.add(ttk.Checkbutton(row,text="Test card",variable=self.sample,command=self.render))
        self.tuning=bar(page)
        self.tuning.pack_forget()
        self.effect_choice=choice(self.tuning,self.style_name,STYLES["glove"],10)
        for caption,var,values in (
                ("Size",self.size,(12,24,36,48,64,80,100,120)),
                ("Power",self.intensity,(10,25,50,72,85,100)),
                ("Speed",self.rate,(1,2,4,6,8,12)),
                ("Angle",self.angle,range(0,360,15))):
            self.tuning.add(ttk.Label(self.tuning,text=caption))
            choice(self.tuning,var,values,4)
        self.tuning.add(ttk.Checkbutton(self.tuning,text="Rainbow",variable=self.rainbow))
        self.corner_bar=bar(page)
        self.corner_bar.pack_forget()
        for caption,var,values in (
                ("Arm",self.length,(12,20,32,42,48,64,80,96,120)),
                ("Angle",self.corner_angle,range(0,360,15))):
            self.corner_bar.add(ttk.Label(self.corner_bar,text=caption))
            choice(self.corner_bar,var,values,4)
        choice(self.corner_bar,self.motion,MOTIONS,9)
        self.corner_bar.add(ttk.Checkbutton(self.corner_bar,text="Rainbow",variable=self.rainbow))
        self.frame_controls=bar(page)
        self.frame_controls.pack_forget()
        self.frame_controls.add(ttk.Label(self.frame_controls,text="Gap around the target"))
        choice(self.frame_controls,self.padding,(0,4,8,12,16,24,32,48),4)
        self.tint_button=self.frame_controls.add(ttk.Checkbutton(self.frame_controls,text="12% tint",variable=self.tinted))
        self.styling=bar(page)
        self.styling.pack_forget()
        self.styling.add(ttk.Label(self.styling,text="Fill"))
        choice(self.styling,self.fill,COLORS,7)
        choice(self.styling,self.opacity,("0","12","25","50"),3)
        self.styling.add(ttk.Label(self.styling,text="%"))
        self.styling.add(ttk.Checkbutton(self.styling,text="Outline",variable=self.outline))
        self.style_button=button(self.styling,"Apply style",self.apply_style)
        self.pad=tk.Canvas(page,width=100,height=260,bd=0,bg="#101d32",highlightthickness=1,
                           highlightcolor="#70c9ff",highlightbackground="#395374",takefocus=True,cursor="crosshair")
        self.pad.pack(fill="x",pady=4)
        self.pad.bind("<Configure>",self._pad_size)
        self.pad.bind("<ButtonPress-1>",self.begin)
        self.pad.bind("<B1-Motion>",self.move)
        self.pad.bind("<ButtonRelease-1>",self.end)
        self.pad.bind("<Motion>",self.position,add="+")
        label(page,textvariable=self.coords)
        label(page,"Click for a reticle, pointer or pin. Drag a pointer for a travel path. The pad maps to the whole primary screen. "
                   "The projection lets clicks pass through, even on solid bars.",style="Muted.TLabel")
        label(page,"Recording tip · Check a sample recording first. A separate overlay can be absent from a capture. "
                   "Hiding or closing this window removes every cover.",style="Draft.TLabel")

    def _build_character(self, page):
        row=bar(page)
        self.avatar_toggle=row.add(ttk.Checkbutton(row,text="Show character",variable=self.show_face,
                                                    command=self.set_character))
        self.character_choice=choice(row,self.character,CHARACTERS,15,self.set_character)
        self.reduce_toggle=row.add(ttk.Checkbutton(row,text="Reduced motion",variable=self.reduced,
                                                    command=self.set_motion))
        row=bar(page)
        row.add(ttk.Label(row,text="Expression"))
        choice(row,self.face,FACES,11,lambda:self.pose("face_set",self.face.get()))
        row.add(ttk.Label(row,text="Direction"))
        choice(row,self.gaze,LOOKS,10)
        button(row,"Look",lambda:self.pose("look",self.gaze.get()))
        button(row,"Point",lambda:self.pose("point",self.gaze.get()))
        button(row,"Move on pad",self.move_avatar)
        self.mirror=tk.Canvas(page,width=100,height=155,bd=0,bg="#101d32",highlightthickness=0)
        self.mirror.pack(fill="x")
        label(page,"Local preview command · 0° is right, 45° is up-right. Use look(90), point(20) or face_set(happy).")
        row=bar(page)
        self.command=choice(row,self.example,EXAMPLES,29)
        self.command.configure(state="normal")
        self.command.bind("<Return>",lambda _:self.try_command())
        button(row,"Try locally",self.try_command)
        row=bar(page)
        button(row,"Release gaze",lambda:self.stop_track("release_gaze"))
        button(row,"Stop movement",lambda:self.stop_track("stop_motion"))
        row=bar(page)
        self.listen=row.add(ttk.Checkbutton(row,text="Allow temporary AI cues",variable=self.cues,command=self.arm))
        label(page,textvariable=self.feed_note)
        label(page,"Try look_at(500,480), then move(orbit,500,480,140,2400). "
                   "For a current mark, look_at(star@2) starts only at revision 2.",style="Muted.TLabel")
        label(page,"Optional Aurora runtime commands · VISUAL_CUE(c1, look_upright) or "
                   "VISUAL_CUE(c2, reticle, 500, 500). Every cue needs a fresh ID. "
                   "These controls do not start a model, listen to audio or capture the screen.",style="Muted.TLabel")

    def _grid(self):
        return 0 if self.grid_step.get()=="Off" else int(self.grid_step.get())

    def _pad_size(self,event):
        height=max(140,round(event.width*self.winfo_screenheight()/max(1,self.winfo_screenwidth())))
        if int(self.pad.cget("height"))!=height:
            self.pad.configure(height=height)
        self._cancel_stroke()
        self._defer()

    def _defer(self):
        if not self.closed and self.resize_id is None:
            self.resize_id=self.after_idle(self._resized)

    def _resized(self):
        self.resize_id=None
        self.render()

    def _tab(self,event=None):
        self._cancel_stroke()
        self._defer()

    def _fit_safety(self,event=None):
        """Keep Show, Hide and Expand reachable at the current Tk font scale."""
        if self.closed:
            return
        width=self.safety.winfo_width()
        buttons=(self.badge,self.show_button,self.fold,self.hide_button)
        sizes=[b.winfo_reqwidth()+6 for b in buttons]
        if sum(sizes)<=width:
            columns=4
        elif max(sizes[0],sizes[2])+max(sizes[1],sizes[3])<=width:
            columns=2
        else:
            columns=1
        if columns!=self._safety_columns:
            self._safety_columns=columns
            for index,b in enumerate(buttons):
                row,col=divmod(index,columns)
                b.grid(row=row,column=col,padx=3,pady=2,sticky="w" if b is self.badge else "ew")
        if self.compact:
            heights=[b.winfo_reqheight()+4 for b in buttons]
            needed=20+sum(max(heights[i:i+columns]) for i in range(0,4,columns))
            minimum=(420,max(59,needed))
            if self.minsize()!=minimum:
                self.minsize(*minimum)

    def toggle_size(self):
        self._cancel_stroke()
        if self.compact:
            self.full.pack(fill="both",expand=True)
            self.minsize(420,460)
            self.geometry(self._normal)
            self.fold.configure(text="Compact")
        else:
            self._normal=f"{self.winfo_width()}x{self.winfo_height()}"
            self.full.pack_forget()
            self.minsize(420,55)
            self.geometry("440x59")
            self.fold.configure(text="Expand")
        self.compact=not self.compact
        self._fit_safety()
        self._defer()

    def show(self):
        """Only a deliberate local action can make ink visible outside the pad."""
        if self.closed or self.layer is not None or self._opening or not self.winfo_ismapped():
            return
        attempt=self._opening=object()
        try:
            self.layer_lease.acquire()
            self.attributes("-topmost",True)
            layer=self.factory(self)
            # Native setup pumps Tk idle callbacks. A Hide, close or unmap wins,
            # even when the factory was still constructing the projection.
            if self._opening is not attempt or self.closed or not self.winfo_ismapped():
                layer.close()
                if not self.closed and self._opening is attempt:
                    self.hide()
                return
            self.layer=layer
            if self.shared:
                self.host.surface_changed(True)
            self._projection_lost=False
            self.lift()
            self.status.set("Screen layer on. Escape here, Hide overlay, or close this window to stop.")
            self.render()
        except Exception as exc:
            if not self.closed and self._opening is attempt:
                self._projection_failed(exc)
                self.render()
        finally:
            if self._opening is attempt:
                self._opening=None

    def hide(self):
        self._projection_lost=False
        self._cancel_stroke()
        self.board.disarm()
        self.cues.set(False)
        self._drop_layer()
        self.status.set("Screen layer and AI cues off. Your own marks remain in the pad.")
        self.render()

    def _drop_layer(self):
        self._opening=None
        layer,self.layer=self.layer,None
        if layer is not None:
            try:
                layer.close()
            except tk.TclError:
                pass
            if self.shared:
                self.host.surface_changed(False)
        self.layer_lease.close()
        if not self.closed:
            self.attributes("-topmost",False)

    def _unmapped(self,event):
        if event.widget is self and not self.closed and (self.layer or self._opening or self.cues.get()):
            self.hide()

    def escape(self,event=None):
        if self.layer or self._opening or self.cues.get() or self.stroke:
            self.hide()
        else:
            self.close()
        return "break"

    def _undo_key(self,event):
        if event.widget is self.command:
            return
        self.undo()
        return "break"

    def _cancel_stroke(self):
        if self.stroke is not None:
            self.board.dragging=False
            self.board.control()
        self.stroke=self.pending=None

    def point(self,event):
        return snap(min(1000,max(0,round(1000*event.x/max(1,self.pad.winfo_width())))),
                    min(1000,max(0,round(1000*event.y/max(1,self.pad.winfo_height())))),self._grid())

    def position(self,event):
        x,y=self.point(event)
        self.coords.set(f"X {x}   Y {y}    ·    {len(self.board.ink)} local marks    ·    coordinates 0–1000")

    def tool_changed(self):
        self._cancel_stroke()
        self.selection=None
        self.styling.pack_forget()
        self.corner_bar.pack_forget()
        self.frame_controls.pack_forget()
        name=TOOLS[self.mode.get()]
        if name in STYLES:
            styles=STYLES[name]
            self.effect_choice.configure(values=styles)
            self.style_name.set(styles[0])
            self.tuning.pack(fill="x",pady=3,before=self.pad)
            self.status.set("Click to place. Drag from start to finish to animate. Erase at the current point.")
        else:
            self.tuning.pack_forget()
        if name in CORNERS:
            self.corner_bar.pack(fill="x",pady=3,before=self.pad)
            if name in FRAMES:
                self.frame_controls.pack(fill="x",pady=3,before=self.pad)
                self.tint_button.state(["!disabled"])
                self.status.set("Drag around the target. Gap leaves space outside it. Try Sky with a soft breathe.")
            else:
                self.status.set("Click to place one L. At 0° it opens right and down. At 180° it opens left and up.")
        elif name=="smart_arrow":
            self.status.set("Click the icon center or drag around a button. The arrow chooses a clear side and leaves a gap.")
        elif name in ARROWS:
            self.status.set("Drag from tail to tip. Change either endpoint later with Select / move.")
        elif name=="select":
            self.status.set("Choose your mark. Drag the body to move or a blue handle to resize. Apply style changes the selection.")
        elif name=="blur":
            self.sample.set(True)
            self.status.set("Drag to blur the synthetic test card. Width sets the blur. On screen this is always an opaque frost cover.")
        elif name=="frost":
            self.status.set("Drag an opaque faceted cover. Color and Width change the pattern. This uses no screen pixels.")
        elif name in COVERS:
            self.status.set("Drag an opaque cover. Verify that your recorder includes it before showing sensitive information.")
        elif name=="erase":
            self.status.set("Click a mark to remove the topmost matching Aurora mark.")
        elif name=="avatar":
            self.status.set("Drag on the pad to position the character.")
            self.show_face.set(True)
            self.set_character()
        elif name not in STYLES:
            self.status.set("Click on the pad." if name in POINTS else "Drag across the pad to draw.")
        self.render()

    def select_mark(self, mark):
        self.selection=mark
        self.tuning.pack_forget()
        self.corner_bar.pack_forget()
        self.frame_controls.pack_forget()
        self.styling.pack_forget()
        if not mark:
            self.status.set("Select one of your own marks. Use Erase mark to remove an AI suggestion.")
            return
        self.width.set(str(mark.width))
        self.color.set(mark.color if mark.color in COLORS else "Sky")
        self.rainbow.set(mark.color=="Rainbow")
        self.fill.set(mark.fill or self.color.get())
        self.opacity.set(str(mark.opacity))
        self.outline.set(mark.outline)
        if mark.effect:
            self.effect_choice.configure(values=STYLES[mark.tool])
            self.style_name.set(mark.effect.style)
            for var,value in ((self.size,mark.effect.size),(self.rate,mark.effect.rate),
                              (self.intensity,mark.effect.power),(self.angle,mark.effect.angle)):
                var.set(str(value))
            self.tuning.pack(fill="x",pady=3,after=self.pad)
        if mark.tool in CORNERS:
            self.motion.set(mark.motion)
            self.length.set(str(mark.size or 42))
            self.corner_angle.set(str(mark.angle))
            self.padding.set(str(mark.padding))
            self.corner_bar.pack(fill="x",pady=3,after=self.pad)
            if mark.tool in FRAMES:
                self.frame_controls.pack(fill="x",pady=3,after=self.corner_bar)
                self.tint_button.state(["disabled"])
        self.styling.pack(fill="x",pady=3,after=self.pad)
        self.status.set(f"Selected {mark.tool}. Drag to move or adjust color and Apply style. Fill applies to boxes, hearts, ellipses and highlights.")
        if mark.tool=="corner":
            self.status.set("Drag the bend to move this L. Drag either blue handle to rotate and resize both arms.")

    def _viewport(self):
        return max(1,self.pad.winfo_width()),max(1,self.pad.winfo_height())

    def apply_style(self):
        m=self.selection
        if not m or m not in self.board.ink:
            self.status.set("Select a current local mark.")
            return
        changes=dict(color=self.color.get())
        if m.effect:
            changes.update(style=self.style_name.get(),size=int(self.size.get()),rate=int(self.rate.get()),
                           power=int(self.intensity.get()),angle=int(self.angle.get()))
            if self.rainbow.get():
                changes["color"]="Rainbow"
        else:
            changes["width"]=int(self.width.get())
            if m.tool in SHAPES:
                changes.update(fill=self.fill.get(),opacity=int(self.opacity.get()),outline=self.outline.get())
            if m.tool in CORNERS:
                changes.update(motion=self.motion.get(),size=int(self.length.get()),angle=int(self.corner_angle.get()))
                if self.rainbow.get():
                    changes["color"]="Rainbow"
                if m.tool in FRAMES:
                    changes["padding"]=int(self.padding.get())
        try:
            self.selection=self.board.restyle(m,changes)
            self.status.set("Style applied. Undo restores the previous version.")
        except ValueError as exc:
            self.status.set(str(exc))
        self.render()

    def begin(self,event):
        self.pad.focus_set()
        self._cancel_stroke()
        self.board.control()
        self.board.dragging=True
        self.stroke=(TOOLS[self.mode.get()],self.point(event),self.color.get(),int(self.width.get()))
        self.stroke_start=self.board.clock()
        if self.stroke[0]=="select":
            self.select_mark(self.board.pick(*self.stroke[1],self._viewport()))
        self.move(event)

    def _corner_settings(self,tool):
        return dict(angle=int(self.corner_angle.get()), size=int(self.length.get()), motion=self.motion.get(),
                    padding=int(self.padding.get()) if tool in FRAMES else 0, tint=tool in FRAMES and self.tinted.get())

    def move(self,event):
        self.position(event)
        if self.stroke is None:
            return
        tool,points,color,width=self.stroke
        end=self.point(event)
        if tool=="avatar":
            self.board.place(*end)
        elif tool=="select":
            self.pending=dragged(self.selection,points,end,self._viewport()) if self.selection else None
        elif tool=="erase":
            return
        elif tool=="smart_arrow":
            coords=points if points==end else points+end
            self.pending=Ink(0,tool,coords,color,width,aim=Aim(gap=42 if len(coords)==2 else 16))
        elif tool in STYLES:
            self.effect_args=(*points,self.style_name.get(),"Rainbow" if self.rainbow.get() else color,int(self.size.get()),
                              int(self.intensity.get()),int(self.rate.get()),int(self.angle.get()),
                              *(() if points==end else end))
            self.pending=pointer_ink(0,tool,self.effect_args,self.stroke_start)
        else:
            if tool=="pen":
                if end!=points[-2:]:
                    # Bound geometry while retaining the newest endpoint and start.
                    if len(points)>=1024:
                        points=tuple(v for i in range(0,len(points),4) for v in points[i:i+2])
                    points+=end
                self.stroke=(tool,points,color,width)
                coords=points if len(points)>=4 else points+end
            else:
                coords=end if tool in POINTS else points[:2]+end
            self.pending=Ink(0,tool,coords,color,width)
            if tool in CORNERS:
                settings=self._corner_settings(tool)
                opacity=12 if settings.pop("tint") else 0
                self.pending=replace(self.pending,**settings,opacity=opacity,started=self.stroke_start,
                                     color="Rainbow" if self.rainbow.get() else color)
        self.render()

    def end(self,event):
        if self.stroke is None:
            return
        self.move(event)
        tool,points,color,width=self.stroke
        try:
            if tool=="erase":
                changed=self.board.draw(tool,self.point(event),viewport=self._viewport())
                self.status.set("Mark erased." if changed else "No Aurora mark at this point.")
            elif tool=="avatar":
                self.status.set("Character moved. Earlier AI movement cancelled.")
            elif tool=="select":
                if self.pending and self.pending!=self.selection:
                    self.board.edit(self.selection,self.pending)
                    self.selection=self.pending
                    if self.selection.tool=="corner":
                        self.length.set(str(self.selection.size))
                        self.corner_angle.set(str(self.selection.angle))
                    self.status.set("Selection moved or resized. Undo restores its previous location.")
            elif tool in STYLES:
                self.board.stamp(tool,self.effect_args)
                self.status.set(f"Added {self.style_name.get()}. Undo or Erase mark removes it.")
            elif tool in CORNERS:
                self.board.draw(tool,self.pending.points,color=self.pending.color,width=width,**self._corner_settings(tool))
                self.status.set("Corner added. Use Select / move to change its angle, size or motion.")
            elif tool=="smart_arrow" and not placement(self.pending,*self._viewport()):
                self.status.set("No room outside this target. Choose a smaller area.")
            elif self.pending:
                self.board.draw(tool,self.pending.points,color=color,width=width)
                self.status.set(f"Added {self.mode.get()}. Undo affects only Aurora’s layer.")
        except ValueError as exc:
            self.status.set(str(exc))
        finally:
            self._cancel_stroke()
            self.render()

    def undo(self):
        self._cancel_stroke()
        self.selection=None
        self.status.set("Last local edit undone." if self.board.undo() else "No local edits to undo.")
        self.render()

    def clear(self):
        self._cancel_stroke()
        self.selection=None
        self.board.clear()
        self.cues.set(False)
        self.status.set("Marks cleared. Undo restores local ink. AI cues are off.")
        self.render()

    def set_character(self):
        self.board.character=self.character.get()
        self.board.show_character(self.show_face.get())
        self.render()

    def set_motion(self):
        self.board.reduced=self.reduced.get()
        self.render()

    def move_avatar(self):
        self.mode.set("Move avatar")
        self.tabs.select(self.page)
        self.tool_changed()

    def pose(self,action,value):
        try:
            self.board.local_command(action,value)
            if not self.board.visible:
                self.show_face.set(True)
                self.set_character()
            else:self.render()
        except ValueError as exc:
            self.status.set(str(exc))

    def stop_track(self, action):
        self.board.local_command(action)
        self.status.set("Gaze released." if action=="release_gaze" else "Movement stopped.")
        self.render()

    def try_command(self):
        text=self.example.get().strip()
        match=re.fullmatch(r"([a-z_]+)(?:\(([#@A-Za-z0-9_, -]{1,76})\))?",text) if len(text)<=96 else None
        if not match:
            self.status.set("Use one short local command from the examples.")
            return
        try:
            args=tuple(v.strip() for v in match[2].split(",")) if match[2] else ()
            if match[1] in ("move","look_at","point_at") and not self.board.visible:
                self.status.set("Choose Show character before trying movement or gaze.")
                return
            self.board.local_command(match[1],*args)
            if match[1] not in MOTION_ACTIONS and (match[1] in ("look","point","face_set") or match[1].startswith("look_")):
                self.face.set(self.board.expression.face)
                if not self.board.visible:
                    self.show_face.set(True)
                    self.set_character()
            if not self.board.listening:
                self.cues.set(False)
            self.status.set("Applied to this local pad. No runtime request sent.")
            self.render()
        except ValueError as exc:
            self.status.set(str(exc))

    def arm(self):
        self.board.disarm()
        self.visual_lease.close()
        if self.cues.get():
            try:
                self.visual_lease.acquire()
                source = getattr(self.host, "visual_snapshot", None)
                self.board.arm(source() if source else self.host.state_cache.get("visual_cues"))
            except (ValueError, OSError, KeyError) as exc:
                self.visual_lease.close()
                self.cues.set(False)
                self.status.set(str(exc) if isinstance(exc, ValueError) else "No fresh Aurora cue feed.")
        self.render()

    def receive(self,snapshot):
        if self.closed or not self.board.listening:
            return
        try:
            previous=self.board.missed
            if self.board.consume(snapshot) or self.board.missed!=previous:
                self.render()
        except ValueError as exc:
            self.cues.set(False)
            self.status.set(str(exc))
            self.render()

    def _projection_failed(self, error):
        self._projection_lost=True
        self._drop_layer()
        self._cancel_stroke()
        self.board.disarm()
        self.cues.set(False)
        self.status.set(f"Projection stopped. Covers are off. {error}")

    def render(self):
        """A drawing error must never strand a visible layer without a timer."""
        try:
            self._redraw()
        except Exception:
            if self.layer is not None:
                self._drop_layer()
                self.board.disarm()
                self.cues.set(False)
            raise
        finally:
            if not self.board.listening:
                self.visual_lease.close()

    def _redraw(self):
        if self.closed:
            return
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer=None
        # Remember expirations before any paint. A slow draw can straddle an
        # expiry, even when a later marks() call has already pruned that item.
        self.board.prune()
        deadlines=[m.expires for m in self.board.suggestions]
        if self.board.visible:
            deadlines.extend(self.board.motion.deadlines(self.board.clock(),
                             self.board.reduced or (self.compact and not self.layer)))
        if self.board._suggested_face:
            deadlines.append(self.board._face_until)
        if not self.compact:
            if self.tabs.select()==str(self.page):
                paint(self.pad,self.board,guide=self._grid(),pending=self.pending,sample=self.sample.get())
                self.pad.delete("handles")
                if self.selection and self.selection in self.board.ink:
                    for x,y in handles(self.pending or self.selection,self._viewport()):
                        px=x*self.pad.winfo_width()/1000
                        py=y*self.pad.winfo_height()/1000
                        self.pad.create_rectangle(px-5,py-5,px+5,py+5,fill="#309cee",outline="#d8f5ff",tags="handles")
            else:
                paint(self.mirror,self.board)
        if self.layer:
            try:
                self.layer.render(self.board)
            except Exception as exc:
                self._projection_failed(exc)
                # Discard the stale AI suggestion on the pad as well.
                return self._redraw()
        self.badge.configure(text="On screen" if self.layer else "Covers off" if self._projection_lost else "Preview",
                             style="Draft.TLabel" if self._projection_lost else "CompactHeader.TLabel")
        self.show_button.state(["disabled" if self.layer else "!disabled"])
        self.hide_button.state(["!disabled" if self.layer or self.board.listening else "disabled"])
        self.hide_button.configure(style="SwitchPrepare.TButton" if self.layer else "TButton")
        self._fit_safety()
        lifetime="Continuous mode. Marks last up to 30 seconds." if self.board.continuous else "Suggestions expire in at most five seconds."
        self.feed_note.set(f"AI cues on · {self.board.received} accepted · {self.board.missed} skipped. "
                           + (self.board.target_notice or lifetime) if self.board.listening else
                           "AI cues off. Only you can show the layer, erase your ink or add a cover.")
        now=self.board.clock()
        marks=self.board.marks()
        if not self.board.reduced and any(m.tool=="blink_line" for m in marks):
            deadlines.append(now+.5)
        if (not self.board.reduced and (self.layer or not self.compact)
                and (any(animated(m) for m in marks) or self.pending and animated(self.pending))):
            deadlines.append(now+1/FPS)
        if (self.board.visible and self.board.character in ANIMATED_CHARACTERS and not self.board.reduced
                and (self.layer or not self.compact)):
            deadlines.append(now+1/6)
        self._schedule(min(deadlines) if deadlines else None)

    def _schedule(self, redraw_at):
        """One timer. Static ink needs a cheap validity check, never a repaint loop."""
        if self.closed or not self.winfo_ismapped():
            return
        delay=None if redraw_at is None else max(1,math.ceil(1000*(redraw_at-self.board.clock())))
        if self.layer is not None and (delay is None or delay>LAYER_CHECK_MS):
            self.timer=self.after(LAYER_CHECK_MS,self._check_layer,redraw_at)
        elif delay is not None:
            self.timer=self.after(delay,self._tick)

    def _check_layer(self, redraw_at):
        self.timer=None
        if self.closed or self.layer is None:
            return
        if not self.winfo_ismapped():
            self.hide()
            return
        try:
            self.layer.verify()
            self._schedule(redraw_at)
        except Exception as exc:
            self._projection_failed(exc)
            self.render()

    def _tick(self):
        self.timer=None
        self.render()

    def _destroyed(self,event):
        if event.widget is self:
            self._shutdown()

    def _shutdown(self):
        if self.closed:
            return
        self.closed=True
        self._drop_layer()
        for handle in (self.timer,self.resize_id):
            if handle is not None:
                self.after_cancel(handle)
        self.timer=self.resize_id=None
        if self.shared:
            self.board.disarm()
        else:
            self.board.close()
        self.visual_lease.close()
        if getattr(self.host,"_markup_window",None) is self:
            self.host._markup_window=None

    def close(self):
        if not self.closed:
            self._shutdown()
            self.destroy()
