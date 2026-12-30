"""Original vector presentation for the offline landing practice lab."""
from __future__ import annotations

import math
import tkinter as tk
from tkinter import font as tkfont

from aurora_environment_canvas import PALETTE

INK = "#101b35"
LIGHT = "#ecf8ff"


def _blend(a, b, mix):
    return "#" + "".join(f"{round(int(a[i:i+2],16)*(1-mix)+int(b[i:i+2],16)*mix):02x}"
                        for i in (1,3,5))


class SkyCanvas(tk.Canvas):
    """Retain the landscape between frames and redraw only changed scene layers."""
    def __init__(self, parent, *, miniature=False, on_resize=None, on_action=None):
        super().__init__(parent, background="#162849", bd=0, highlightthickness=2,
                         highlightbackground="#243d66", highlightcolor=PALETTE["Sky"],
                         height=130 if miniature else 285, width=120, takefocus=bool(on_action))
        self.mini = miniature
        self.on_resize = on_resize
        self.on_action = on_action
        self.size = None
        self.last = {}
        self.projected = {}
        self.hits = []
        self.camera = (.5, .5, 1.)
        self._fonts = {}
        self._last_width = 0
        self.draws = 0
        self.bind("<Configure>", self._resize)
        if on_action:
            for sequence, action in (("<ButtonPress-1>","press"),("<B1-Motion>","move"),
                                     ("<ButtonRelease-1>","release"),("<ButtonPress-3>","point")):
                self.bind(sequence, lambda e, a=action:self._act(a,e))

    def _resize(self, event):
        if self._last_width != event.width:
            self._last_width = event.width
            height = (max(105, min(185, round(event.width*.48))) if self.mini
                      else max(205, min(430, round(event.width*.53))))
            if abs(height - self.winfo_reqheight()+4)>1:
                self.configure(height=height)
        self.size = None
        if self.on_resize:
            self.on_resize(self)

    def _act(self, action, event):
        if action == "press":
            self.focus_set()
        if not self.size:
            return "break"
        p = (max(0., min(1., event.x/self.w)),max(0.,min(1.,event.y/self.h)))
        target = next((t for t,x,y,rx,ry in reversed(self.hits)
                       if abs(event.x-x)<=rx and abs(event.y-y)<=ry),None)
        self.on_action(action, target, self.world(p), p)
        return "break"

    def world(self, normalized):
        cx,cy,zoom = self.camera
        return (min(1.,max(0.,cx+(normalized[0]-.5)/zoom)),
                min(1.,max(0.,cy+(normalized[1]-.5)/zoom)))

    def screen(self, position):
        cx,cy,zoom = self.camera
        return (self.w*(.5+(position[0]-cx)*zoom), self.h*(.5+(position[1]-cy)*zoom))

    def _font(self, pixels, *, bold=False):
        key = max(9,round(pixels)), bold
        if key not in self._fonts:
            if len(self._fonts) >= 32:
                self._fonts.clear()
            self._fonts[key] = tkfont.Font(root=self,family="Segoe UI", size=-key[0],
                                           weight="bold" if bold else "normal")
        return self._fonts[key]

    def _fit(self, value, pixels, limit, *, bold=True):
        font = self._font(pixels, bold=bold)
        if font.measure(value) <= limit:
            return value, font
        lo,hi = 0,len(value)
        while lo < hi:
            mid = (lo+hi+1)//2
            if font.measure(value[:mid]+"…")<=limit:
                lo=mid
            else:
                hi=mid-1
        return value[:lo]+"…", font

    def _oval(self, layer, x, y, rx, ry, fill, outline="", width=1, **kwargs):
        return self.create_oval(x-rx,y-ry,x+rx,y+ry,fill=fill,outline=outline,
                                width=max(1,round(width)),tags=layer,**kwargs)

    def _line(self, layer, points, color, width=1, **kwargs):
        return self.create_line(*points,fill=color,width=max(1,round(width)),
                                capstyle=tk.ROUND,joinstyle=tk.ROUND,tags=layer,**kwargs)

    def _landscape(self):
        w,h = self.w,self.h
        sky = ("#101d3c", "#235079", "#88799b", "#ffa676")
        count = 28 if self.mini else 60
        for n in range(count):
            u = 3*n/count
            i = int(u)
            self.create_rectangle(0,n*h/count,w,(n+1)*h/count+1,outline="",
                                  fill=_blend(sky[i],sky[i+1],u-i),tags="sky")
        x,y = .81*w,.35*h
        for r,c in ((.20,"#52678c"),(.156,"#777892"),(.128,"#a88b91"),(.11,"#ffd38f")):
            self._oval("sky",x,y,r*h,r*h,c)
        for n in range(15):
            x,y = (.036+.069*n)*w,(.065+((37*n)%33)/100)*h
            self._oval("sky",x,y,.9,.9,"#93c7dd")
        for x,y,r in ((.21,.43,.11),(.77,.40,.19),(.52,.56,.11),(.025,.31,.13)):
            for dx,dy,lw in ((0,0,.011),(.04,.03,.006),(-.012,-.03,.005)):
                self._line("sky",((x+dx)*w,(y+dy)*h,(x+dx+r*.65)*w,(y+dy)*h),"#9ba3bb",lw*h)
        for color, ridge in (
            ("#605c82",[(0,.54),(.16,.64),(.36,.48),(.47,.59),(.54,.54),(.67,.68),(.88,.51),(1,.59)]),
            ("#364671",[(0,.61),(.07,.56),(.32,.74),(.52,.62),(.62,.71),(.76,.63),(.88,.69),(1,.52)]),
            ("#243758",[(0,.65),(.20,.75),(.34,.69),(.52,.75),(.72,.73),(.89,.63),(1,.68)]),
            ("#152942",[(0,.71),(.16,.80),(.42,.76),(.73,.77),(1,.70)]),
            ("#102037",[(0,.93),(.15,.89),(.44,.91),(.72,.87),(1,.89)])):
            path = [v for x,y in ridge for v in (x*w,y*h)]
            self.create_polygon(0,h,*path,w,h,fill=color,outline="",tags="sky")
        for n in range(12):
            x,y = (n*.095-.04)*w,(.92+.018*math.sin(n))*h
            self._line("sky",(x,y,x+.046*w,y),"#304864",.006*h)

    def _label(self, target, node, x, y, scale):
        font_size = (12 if target=="banner" else 16)*scale
        text, font = self._fit(node.label,font_size,(.30 if self.mini else .33)*self.w)
        rx = max(18,font.measure(text)/2+8)
        ry = max(8,font.metrics("linespace")/2+3)
        self.hits.append((target,x,y,rx,ry))
        if self._dirty(target,(node,scale,x,y)):
            if target == "banner":
                self._line(target,(x-rx+ry,y,x+rx-ry,y),INK,2*ry)
            self.create_text(x+1,y+1,text=text,fill=INK,font=font,tags=target)
            self.create_text(x,y,text=text,fill=PALETTE[node.paint],font=font,tags=target)

    def _zone(self, x, y, s, color):
        tag = "zone"
        for w,c,stroke in ((1.15,INK,6),(1.,color,3),(.72,color,1),(.22,LIGHT,2)):
            self._oval(tag,x,y,s*w,s*.26*w,"",c,stroke*s/55)
        self._line(tag,(x+s*.88,y-s*.09,x+s*.88,y-s*.93),LIGHT,s*.035)
        self.create_polygon(x+s*.89,y-.91*s,x+s*1.34,y-.78*s,x+s*.89,y-.61*s,
                            fill=color,outline=INK,tags=tag)

    def _diver(self, x, y, s, color, t):
        tag = "diver"
        open_ = min(1., max(0., (t-.25)/.16)) * min(1., max(0.,(1.-t)/.08))
        angle = .48*(1-open_) if t<.85 else 0.
        def xy(dx,dy):
            return (x+s*(dx*math.cos(angle)-dy*math.sin(angle)),
                    y+s*(dy*math.cos(angle)+dx*math.sin(angle)))
        if open_>.02:
            radius = (1.+2.4*open_)*s
            cy = y-(3.4+1.65*open_)*s
            for u in (-1,-.33,.33,1):
                self._line(tag,(x+u*radius,cy,*xy(u*.4,-1.6)),LIGHT,s*.055)
            for i,fill in enumerate((color,LIGHT,color,LIGHT,color)):
                a,b = (i/5)*math.pi,((i+1)/5)*math.pi
                path = [v for j in range(7) for v in (x+radius*math.cos(a+(b-a)*j/6),
                                                        cy-radius*.58*math.sin(a+(b-a)*j/6))]
                left,right = x+radius*math.cos(b),x+radius*math.cos(a)
                self.create_polygon(*path,left,cy,(left+right)/2,cy-.16*s,right,cy,
                                    fill=fill,outline=INK,tags=tag)
        elif t<.85:
            for u in (-1.,.1,1.):
                self._line(tag,(*xy(u*.7,-3.2),*xy(u*.8,-3.2-.7*(1+abs(u)))),"#bde8fa",.09*s)
        for sign in (-1,1):
            for limb in (((0,-1.0),(sign*.42,-.6),(sign*.67,0)),
                         ((0,-1.75),(sign*.56,-1.39),(sign*.85,-1.8-open_*.67))):
                pts = [v for pos in limb for v in xy(*pos)]
                self._line(tag,pts,INK,s*.40)
                self._line(tag,pts,LIGHT,s*.21)
        self._line(tag,(*xy(0,-1.12),*xy(0,-1.87)),INK,s*1.05)
        self._line(tag,(*xy(0,-1.12),*xy(0,-1.87)),color,s*.72)
        self._oval(tag,*xy(0,-2.45),s*.68,s*.68,color,INK,s*.13)
        self._oval(tag,*xy(.16,-2.46),s*.53,s*.32,INK)
        self._line(tag,(*xy(.09,-2.55),*xy(.38,-2.55)),LIGHT,.12*s)

    def _avatar(self,x,y,r,color,pose,goal):
        tag = "avatar"
        y -= pose.lift*r
        dx,dy = goal[0]-x,goal[1]-y
        distance = max(1,math.hypot(dx,dy))
        ux,uy = dx/distance,dy/distance
        for side in (-1,1):
            hand_x = x + side*r*(1.27+pose.arms*.16)
            hand_y = y + r*(.46-1.45*pose.arms)
            pointing = side*dx >= 0 and pose.reach > 0
            if pointing:
                hand_x += (x+r*2.09*ux-hand_x)*pose.reach
                hand_y += (y+r*2.09*uy-hand_y)*pose.reach
            elbow = (x+side*r*1.12,y+r*(.52-.65*pose.arms))
            path = (x+side*r*.74,y+.2*r,*elbow,hand_x,hand_y)
            self._line(tag,path,INK,.29*r,smooth=True)
            self._line(tag,path,color,.15*r,smooth=True)
            if pointing:
                finger = (hand_x,hand_y,hand_x+.42*r*ux*pose.reach,hand_y+.42*r*uy*pose.reach)
                self._line(tag,finger,INK,r*.30)
                self._line(tag,finger,LIGHT,r*.17)
            self._oval(tag,hand_x,hand_y,r*.21,r*.21,LIGHT,INK,.07*r)
        self._oval(tag,x,y+.12*r,1.05*r,1.01*r,"#141939")
        self._oval(tag,x,y,r,r,color,INK,.09*r)
        self._oval(tag,x,y+.02*r,r*.83,r*.76,INK)
        for side in (-1,1):
            ex = x+r*(side*.32+pose.gaze*.13*ux)
            ey = y+r*(-.15+side*pose.tilt*.38+pose.gaze*.13*uy)
            if pose.arms>.7:
                self._line(tag,(ex-r*.12,ey,ex,ey-.19*r,ex+r*.12,ey),LIGHT,r*.098,smooth=True)
            else:
                self._oval(tag,ex,ey,.096*r,.16*r,LIGHT)
            self._line(tag,(ex-r*.11,y+r*.13,ex+r*.11,y+r*.13),"#ed8ba2",r*.06)
        self._line(tag,(x-.26*r,y+.24*r,x,y+r*(.26+pose.smile*.4),
                        x+.26*r,y+.24*r),LIGHT,.074*r,smooth=True)
        self._line(tag,(x-.23*r,y-.87*r,x+.23*r,y-.87*r),LIGHT,.042*r)

    def _dirty(self, layer, key):
        if self.last.get(layer) == key:
            return False
        self.last[layer] = key
        self.delete(layer)
        self.draws += 1
        return True

    def placeholder(self, message):
        size = (self.winfo_width(),self.winfo_height())
        if self.last.get("placeholder") != (size, message):
            self.delete("all")
            self.size = None
            self.hits = []
            self.last = {"placeholder":(size,message)}
            self.create_text(size[0]/2,size[1]/2,text=message,fill=LIGHT,
                             font=self._font(13,bold=True),width=max(100,size[0]-18))

    def draw(self, frame):
        w,h = self.winfo_width(),self.winfo_height()
        if w<64 or h<64:
            return
        if self.size != (w,h):
            self.size = (self.w,self.h) = (w,h)
            self.delete("all")
            self.last.clear()
            self._landscape()
        self.camera = frame["inputs"].camera
        scale = max(.42,min(1.4,w/770,h/370))*math.sqrt(self.camera[2])
        nodes = frame["objects"]
        coords = {name:self.screen(node.position) for name,node in nodes.items()}
        self.projected = coords
        self.hits = []
        initial = self.draws
        for name in ("banner","title","zone","diver","avatar"):
            if name not in nodes:
                if name in self.last:
                    self.delete(name)
                    del self.last[name]
                continue
            node = nodes[name]
            x,y = coords[name]
            color = PALETTE[node.paint]
            if name in ("banner","title"):
                self._label(name,node,x,y,scale)
            elif name == "zone":
                self.hits.append((name,x,y,60*scale,22*scale))
                if self._dirty(name,(node,x,y,scale)):
                    self._zone(x,y,56*scale,color)
            elif name == "diver":
                self.hits.append((name,x,y-18*scale,17*scale,24*scale))
                if self._dirty(name,(node,x,y,scale,frame["progress"])):
                    self._diver(x,y,13*scale,color,frame["progress"])
            elif name == "avatar":
                self.hits.append((name,x,y,36*scale,36*scale))
                if self._dirty(name,(node,x,y,scale,frame["pose"],coords["zone"])):
                    self._avatar(x,y,32*scale,color,frame["pose"],coords["zone"])
        selected = frame["inputs"].selected
        if self._dirty("selection",(selected,coords.get(selected),scale)):
            if selected in coords:
                x,y = coords[selected]
                self._oval("selection",x,y,43*scale,43*scale,"",LIGHT,1,dash=(3,4))
        marks = frame["marks"]
        positions = [coords.get(m.target) or (m.viewport_point[0]*w,m.viewport_point[1]*h) for m in marks]
        if self._dirty("annotations",(marks,positions,scale)):
            for m,(x,y) in zip(marks,positions):
                if m.kind == "ring":
                    radius = (68 if m.target=="zone" else 42)*scale
                    ry = radius*(.36 if m.target=="zone" else 1.)
                    self._oval("annotations",x,y,radius,ry,"",INK,5*scale)
                    self._oval("annotations",x,y,radius,ry,"",PALETTE["Amber"],2*scale)
                else:
                    dx,dy = (1 if x<w/2 else -1),(1 if y<h/2 else -1)
                    arrow = (x+dx*77*scale,y+dy*52*scale,x+dx*9*scale,y+dy*6*scale)
                    self._line("annotations",arrow,INK,6*scale,arrow="last")
                    self._line("annotations",arrow,PALETTE["Amber"],3*scale,arrow="last")
                if m.caption and not self.mini:
                    text,font = self._fit(m.caption,13*scale,w*.62)
                    radius = font.measure(text)/2+10
                    cx = max(radius+3,min(w-radius-3,x))
                    cy = max(16,min(h-16,y-55*scale if y>65*scale else y+55*scale))
                    self._line("annotations",(cx-radius+8,cy,cx+radius-8,cy),INK,font.metrics("linespace")+6)
                    self.create_text(cx,cy,text=text,font=font,fill=PALETTE["Amber"],tags="annotations")
        if self.draws != initial:
            for layer in ("zone","banner","title","selection","diver","avatar","annotations"):
                self.tag_raise(layer)
