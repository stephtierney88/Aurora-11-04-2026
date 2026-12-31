"""Ephemeral, bounded visual requests. No provider, Tk, input or capture dependencies."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
import json
import math
import re
from threading import RLock
import time
import uuid

from aurora_avatar_effects import Effect, STYLES, location, animated
from aurora_avatar_motion import (ACTIONS as MOTION_ACTIONS, PATHS, CharacterMotion,
                                  current_mark, motion_args, target_ref)
from aurora_avatar_cast import ROSTER
from aurora_avatar_guidance import Aim, arrow_args, follow_arrow, placement
from aurora_avatar_motion import Target
from aurora_buddy_targets import Binding, TargetLost

SCHEMA = "aurora.visual-cues.v1"
LOOKS = {"right":0, "upright":45, "up":90, "upleft":135,
         "left":180, "downleft":225, "down":270, "downright":315}
FACES = ("happy","curious","focused","surprised","wink","sleepy","confused","cheer","neutral","love","goofy")
CHARACTERS = ("Orbit","Pixel cat","Cinder owl",*ROSTER)
ANIMATED_CHARACTERS = ("Cinder owl",*ROSTER)
COLORS = {"Mint":"#38f2bc","Gold":"#ffd55d","Sky":"#53ceff","Pink":"#ff78a9",
          "Violet":"#ad98ff","Red":"#ff4852","White":"#ffffff","Ink":"#101727"}
POINTS = ("reticle","spotlight","pin","corner")
BOXES = ("highlight","corners","brackets","box","ellipse","whiteout","blackout","frost","blur","heart")
ARROWS = ("stick_arrow","filled_arrow","arc_arrow","double_arrow","dash_arrow")
LINES = ("arrow","line","blink_line","underline","highlighter",*ARROWS)
COVERS = ("whiteout","blackout","frost","blur")
FRAMES = ("brackets","corners")
CORNERS = ("corner",*FRAMES)
MOTIONS = ("still","breathe","flash")
SHAPES = ("box","ellipse","highlight","heart",*FRAMES)
TOOLS = POINTS + LINES + BOXES + tuple(STYLES) + ("pen","erase","smart_arrow")
SAFE_TOOLS = frozenset(TOOLS) - {"pen","erase",*COVERS}
WINDOW = 8.0
MAX_CUES = 16


def _integer(value, low=0, high=1000):
    if type(value) is str and re.fullmatch(r"-?[0-9]{1,4}", value):
        value = int(value)
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"Use whole numbers between {low} and {high}.")
    return value


def _color(value, *, rainbow=False):
    if type(value) is str:
        if value in COLORS or (rainbow and value=="Rainbow"):
            return value
        if re.fullmatch("#[A-Fa-f0-9]{6}",value) and value!="#010203":
            return value.upper()
    raise ValueError("Choose a palette color or a visible #RRGGBB value.")


def _properties(raw, *, create):
    """Closed geometry and style vocabulary, with a stable duplicate identity."""
    def unique(items):
        if len(dict(items))!=len(items):
            raise ValueError("Repeated property.")
        return dict(items)
    if type(raw) is not str or len(raw)>768:
        raise ValueError("Use one small JSON style object.")
    try:
        values = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, RecursionError) as exc:
        raise ValueError("Invalid shape or edit object.") from exc
    common={"points","color","width","fill","opacity","outline","padding","motion","angle","size"}
    options={"kind"} if create else {"style","size","power","rate","angle"}
    if type(values) is not dict or not values or set(values)-common-options:
        raise ValueError("Unsupported mark properties.")
    if create and (values.get("kind") not in (*SHAPES,"corner") or "points" not in values):
        raise ValueError("Choose a box, ellipse, heart, highlight, corner, brackets or corners with coordinates.")
    drawing=create and values.get("kind")=="heart" and values.get("motion")=="draw"
    if "motion" in values and values["motion"] not in MOTIONS and not drawing:
        raise ValueError("Choose still, breathe or flash.")
    if "padding" in values:
        values["padding"]=_integer(values["padding"],0,48)
    if create:
        if "padding" in values and values["kind"] not in FRAMES:
            raise ValueError("Only two or four corners take padding.")
        if values["kind"] not in CORNERS and ({"angle","size"} & set(values) or "motion" in values and not drawing):
            raise ValueError("Choose a corner tool for angle, size and motion.")
        if values["kind"]=="corner" and {"fill","opacity","outline"} & set(values):
            raise ValueError("A single L has no interior. Choose color and width.")
    if create and values["kind"] in FRAMES and values.get("outline") is False:
        raise ValueError("Keep the corner strokes visible.")
    if "points" in values:
        p=values["points"]
        lengths=(2,4) if not create else (2,) if values["kind"]=="corner" else (4,)
        if type(p) is not list or len(p) not in lengths:
            raise ValueError("Use two or four coordinates.")
        values["points"]=[_integer(n) for n in p]
        if create and len(p)==4 and (values["points"][0]==values["points"][2] or values["points"][1]==values["points"][3]):
            raise ValueError("Choose a visible region.")
    for key in ("color","fill"):
        if key in values:
            values[key]=_color(values[key],rainbow=key=="color" and (not create or values["kind"] in CORNERS))
    for key,lo,hi in (("size",12,120),("power",1,100),("rate",1,12),("angle",-360,360),("width",1,16)):
        if key in values:
            values[key]=_integer(values[key],lo,hi)
    if "angle" in values:
        values["angle"]%=360
    if "style" in values and not any(values["style"] in group for group in STYLES.values()):
        raise ValueError("Unknown pointer style.")
    if "opacity" in values and (type(values["opacity"]) is not int or values["opacity"] not in (0,12,25,50)):
        raise ValueError("Choose 0, 12, 25 or 50 percent fill.")
    if "outline" in values and type(values["outline"]) is not bool:
        raise ValueError("Outline must be true or false.")
    if create and not values.get("outline",True) and not values.get("opacity",25 if "fill" in values or values["kind"]=="highlight" else 0):
        raise ValueError("A shape needs a visible outline or fill.")
    return json.dumps(values,sort_keys=True,separators=(",",":"))


def _effect_args(name, values):
    if not (2 <= len(values) <= 8 or len(values) == 10):
        raise ValueError("Use x, y, style, color, size, power, speed, angle and an optional end point.")
    options = [STYLES[name][0], "Sky", 48, 72, 4, 0]
    options[:len(values[2:8])] = values[2:8]
    style, color, size, power, rate, angle = options
    if type(style) is not str or style not in STYLES[name]:
        raise ValueError("Choose a supported pointer style and palette color.")
    return (*_pair(*values[:2]), style, _color(color,rainbow=True), _integer(size,12,120), _integer(power,1,100),
            _integer(rate,1,12), _integer(angle,-360,360)%360, *(_integer(v) for v in values[8:]))


def parse_cue(args):
    """Only display actions. No arbitrary text, file, wake or window operations."""
    if type(args) not in (list,tuple) or not 2 <= len(args) <= 12:
        raise ValueError("Use VISUAL_CUE(unique_id, action, optional numbers).")
    key, name, *values = args
    if type(key) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", key) or type(name) is not str:
        raise ValueError("Use a short alphanumeric cue ID and a named action.")
    name = name.lower()
    if name in MOTION_ACTIONS:
        return key,name,motion_args(name,values,_integer)
    if name.startswith("look_") and name[5:] in LOOKS and not values:
        return key, "look", (LOOKS[name[5:]],)
    if name in ("look","point") and len(values)==1:
        v = values[0]
        if type(v) is str and v in LOOKS:
            return key, name, (LOOKS[v],)
        return key, name, (_integer(v,-360,360)%360,)
    if name=="face_set" and len(values)==1 and type(values[0]) is str and values[0] in FACES:
        return key, name, tuple(values)
    if name in ("undo","erase") and not values:
        return key, name, ()
    if name=="shape" and len(values)==1:
        return key, name, (_properties(values[0],create=True),)
    if (name=="revise" and len(values)==3 and type(values[0]) is str
            and re.fullmatch(r"[A-Za-z0-9_-]{1,48}",values[0])):
        return key, name, (values[0],_integer(values[1],1,2048),_properties(values[2],create=False))
    if name=="dismiss" and len(values)==1:
        return key, name, (target_ref(values[0]),)
    if name=="slide" and len(values)==4:
        ref=target_ref(values[0])
        if "@" not in ref:
            raise ValueError("Use slide with the current pointer ID@revision, x, y and milliseconds.")
        return key, name, (ref,*_pair(*values[1:3]),_integer(values[3],80,3800))
    if name=="smart_arrow":
        return key,name,arrow_args(values,_integer,_color,LOOKS)
    if name in STYLES:
        return key, name, _effect_args(name, values)
    if name=="corner" and 2<=len(values)<=4:
        return key, name, (*_pair(*values[:2]),_integer(values[2],-360,360)%360 if len(values)>2 else 0,
                           _integer(values[3],12,120) if len(values)>3 else 48)
    if name in ("highlighter",*ARROWS) and len(values) in (4,5,6):
        coords = tuple(_integer(v) for v in values[:4])
        color = _color(values[4]) if len(values)>=5 else "Gold"
        if coords[:2]==coords[2:]:
            raise ValueError("Choose two distinct ends for this stroke.")
        default = 6 if name=="highlighter" else 4
        return key, name, (*coords, color, _integer(values[5],1,16) if len(values)==6 else default)
    if name in SAFE_TOOLS and len(values)==(2 if name in POINTS else 4):
        coords = tuple(_integer(v) for v in values)
        if len(coords)==4 and (coords[:2]==coords[2:] or
                name in BOXES and (coords[0]==coords[2] or coords[1]==coords[3])):
            raise ValueError("Choose a visible line or rectangle.")
        return key, name, coords
    raise ValueError("Choose a supported visual cue. Covers and freehand ink are operator-only.")


def validate_hold(action,args,hold_ms):
    """Optional playback on an explicitly extended board. Never renew an existing ID."""
    if type(hold_ms) is not int or not 6000<=hold_ms<=30000:
        raise ValueError("Use a visual hold of 6000 to 30000 ms.")
    if action == "move" and args[0] == "route":
        if hold_ms < args[-1] + 500:
            raise ValueError("Leave half a second after the last waypoint.")
        return
    if not (action in SAFE_TOOLS or action in ("shape","look_at","point_at")
            or action=="move" and args[0] in PATHS):
        raise ValueError("Only new marks, target locks and geometric paths support a hold.")


class CueMailbox:
    """One runtime epoch. A used ID never creates another cue or extends its life."""
    schema = SCHEMA
    parse = staticmethod(parse_cue)

    def __init__(self, *, clock=time.time):
        self._clock = clock
        self._lock = RLock()
        self._epoch = uuid.uuid4().hex
        self._seen = {}
        self._recent = deque(maxlen=MAX_CUES)

    def _identity(self, args):
        return args

    def offer(self, args):
        key, action, args = self.parse(args)
        identity = self._identity(args)
        with self._lock:
            if key in self._seen:
                seq, old_action, original = self._seen[key]
                if (action,identity) != (old_action,original):
                    raise ValueError("This visual cue ID was used for a different action.")
                return dict(sequence=seq,duplicate=True,display_confirmed=False)
            if len(self._seen) >= 2048:
                raise ValueError("Visual cue ID budget exhausted for this runtime.")
            now = self._clock()
            seq = len(self._seen)+1
            self._seen[key] = (seq,action,identity)
            self._recent.append((seq,now,(key,action,*args)))
            return dict(sequence=seq,duplicate=False,display_confirmed=False)

    def snapshot(self):
        with self._lock:
            now = self._clock()
            return dict(schema=self.schema,epoch=self._epoch,through=len(self._seen),
                        cues=[dict(seq=n,issued=at,args=list(args)) for n,at,args in self._recent
                              if 0 <= now-at < WINDOW])

    @classmethod
    def validate(cls, snapshot):
        """Validate a bounded snapshot completely before consuming any part."""
        if (type(snapshot) is not dict or set(snapshot)!={"schema","epoch","through","cues"}
                or snapshot.get("schema")!=cls.schema or type(snapshot["epoch"]) is not str
                or not re.fullmatch("[a-f0-9]{32}",snapshot["epoch"])
                or type(snapshot["through"]) is not int or not 0<=snapshot["through"]<=2048
                or type(snapshot["cues"]) is not list or len(snapshot["cues"])>MAX_CUES):
            raise ValueError("A fresh local cue feed is required.")
        rows=[]
        ids=set()
        previous=0
        for row in snapshot["cues"]:
            if (type(row) is not dict or set(row)!={"seq","issued","args"} or type(row["seq"]) is not int
                    or not previous<row["seq"]<=snapshot["through"] or type(row["issued"]) not in (float,int)
                    or not 0<row["issued"]<1e11 or type(row["args"]) is not list):
                raise ValueError("Invalid visual cue record.")
            key, action, args = cls.parse(row["args"])
            if key in ids:
                raise ValueError("Repeated cue ID in the feed. Enable listening again.")
            ids.add(key)
            rows.append((row["seq"],row["issued"],key,action,args))
            previous = row["seq"]
        return snapshot["epoch"],snapshot["through"],rows


MAILBOX = CueMailbox()


@dataclass(frozen=True)
class Ink:
    key: int
    tool: str
    points: tuple
    color: str
    width: int
    expires: float | None = None
    effect: Effect | None = None
    cue_id: str = ""
    revision: int = 1
    fill: str = ""
    opacity: int | None = None
    outline: bool = True
    padding: int = 0
    motion: str = "still"
    started: float = 0.
    angle: int = 0
    size: int = 0
    aim: Aim | None = None

    def __post_init__(self):
        if self.opacity is None:
            object.__setattr__(self,"opacity",25 if self.tool=="highlight" else 0)


def guide_ink(key, args, expires=None, cue_id="", marks=()):
    mode,*points,angle,gap,length,color,width=args
    target=None
    if mode=="mark":
        if expires is None:
            raise ValueError("Choose a point or rectangle for a permanent local arrow.")
        target=Target.resolve((points[0],"center"),marks)
        if not target:return None
        parent=target.find(marks)
        if not parent or not (parent.tool in POINTS+BOXES or parent.effect):return None
        points=parent.points
    return Ink(key,"smart_arrow",tuple(points),color,width,expires,cue_id=cue_id,
               aim=Aim(angle,gap,length,target))


def pointer_ink(key, name, args, now, expires=None, cue_id=""):
    """Construct a pointer from normalized, palette-checked cue values."""
    x,y,style,color,size,power,rate,angle,*end = args
    return Ink(key,name,(x,y,*end),color,4,expires,Effect(style,size,power,rate,angle,now),cue_id)


def shape_ink(key, raw, expires=None, cue_id="", now=0.):
    style=json.loads(raw)
    color=style.get("color","Pink" if style["kind"]=="heart" else "Sky")
    opacity=style.get("opacity",25 if "fill" in style or style["kind"]=="highlight" else 0)
    motion=style.get("motion","still")
    if motion=="draw" and expires is None:motion="still"
    return Ink(key,style["kind"],tuple(style["points"]),color,style.get("width",4),
               expires,cue_id=cue_id,fill=style.get("fill",color) if opacity else "",
               opacity=opacity,outline=style.get("outline",True),
               padding=style.get("padding",12 if style["kind"] in FRAMES else 0),
               motion=motion,started=now,angle=style.get("angle",0),
               size=style.get("size",48 if style["kind"]=="corner" else 0))


def revised(mark, raw, now):
    """Apply validated properties atomically without changing ownership or expiry."""
    updates=json.loads(raw)
    if mark.aim and mark.aim.target and "points" in updates:
        raise ValueError("Move the target to reposition its attached arrow.")
    points=tuple(updates.pop("points",mark.points))
    color=updates.pop("color",mark.color)
    if mark.effect:
        if set(updates)-{"size","power","angle","style","rate"}:
            raise ValueError("Use pointer style, size, power, rate and angle.")
        if updates.get("style",mark.effect.style) not in STYLES[mark.tool]:
            raise ValueError("This style belongs to a different pointer.")
        if points!=mark.points:
            updates["start"]=now
            updates.update(travel_start=0.,travel_ms=0)
        return replace(mark,points=points,color=color,effect=replace(mark.effect,**updates),
                       revision=mark.revision+1)
    if len(points)!=len(mark.points) or color=="Rainbow" and mark.tool not in CORNERS:
        raise ValueError("Keep the coordinate count and choose a fixed color.")
    if len(points)==4 and (points[:2]==points[2:] or (mark.tool in BOXES or mark.aim) and
                           (points[0]==points[2] or points[1]==points[3])):
        raise ValueError("Choose visible geometry.")
    if mark.tool in SHAPES:
        if "fill" in updates and "opacity" not in updates and not mark.opacity:
            updates["opacity"]=25
        if updates.get("opacity") and not mark.fill:
            updates.setdefault("fill",color)
        if not updates.get("outline",mark.outline) and not updates.get("opacity",mark.opacity):
            raise ValueError("A shape needs a visible outline or fill.")
    allowed={"width"}
    if mark.tool in SHAPES:
        allowed.update(("fill","opacity","outline"))
    if mark.tool in FRAMES:
        if updates.get("outline") is False:
            raise ValueError("Keep the corner strokes visible.")
        allowed.add("padding")
    if mark.tool in CORNERS:
        allowed.update(("motion","angle","size"))
    if set(updates)-allowed:
        raise ValueError("Unsupported properties for this mark.")
    return replace(mark,points=points,color=color,revision=mark.revision+1,**updates)


@dataclass(frozen=True)
class Expression:
    face: str = "happy"
    gaze: int = 0
    pointing: bool = False


def handles(mark, viewport=(1280,720)):
    if mark.tool=="corner":
        w,h=viewport
        scale=max(.38,min(w/1280,h/720))
        angle=math.radians(mark.angle)
        size=scale*mark.size
        x,y=mark.points
        return tuple((x+dx*size*1000/w,y+dy*size*1000/h) for dx,dy in (
            (math.cos(angle),-math.sin(angle)),(math.sin(angle),math.cos(angle))))
    if mark.tool in BOXES or (mark.aim and len(mark.points)==4):
        x,y,right,bottom=mark.points
        return ((x,y),(right,y),(right,bottom),(x,bottom))
    if mark.tool in LINES:
        return (mark.points[:2],mark.points[2:])
    return ()


def dragged(mark, start, end, viewport=(1280,720)):
    """Move within the pad, or resize from a line endpoint or rectangle handle."""
    if start==end:
        return mark
    points=list(mark.points)
    choices=[(math.dist(p,start),i) for i,p in enumerate(handles(mark,viewport))]
    distance,index=min(choices,default=(float("inf"),None))
    if distance>22 or (mark.tool=="corner" and math.dist(mark.points,start)<distance):
        index=None
    if index is not None:
        if mark.tool=="corner":
            w,h=viewport
            dx,dy=(end[0]-points[0])*w/1000,(end[1]-points[1])*h/1000
            if dx==dy==0:
                return mark
            angle=round(math.degrees(math.atan2(-dy,dx))+index*90)%360
            length=round(math.hypot(dx,dy)/max(.38,min(w/1280,h/720)))
            return replace(mark,size=max(12,min(120,length)),angle=angle,revision=mark.revision+1)
        if mark.tool in BOXES or mark.aim:
            points[(0,2,2,0)[index]]=end[0]
            points[(1,1,3,3)[index]]=end[1]
        else:
            points[2*index:2*index+2]=end
        if (points[:2]==points[2:] or (mark.tool in BOXES or mark.aim) and
                (points[0]==points[2] or points[1]==points[3])):
            return mark
    else:
        for axis in (0,1):
            group=points[axis::2]
            diff=min(1000-max(group),max(-min(group),end[axis]-start[axis]))
            points[axis::2]=[x+diff for x in group]
    return (replace(mark,points=tuple(points),revision=mark.revision+1)
            if tuple(points)!=mark.points else mark)


def _pair(x,y):
    return _integer(x), _integer(y)


def snap(x,y,grid=0):
    grid = _integer(grid,0,250)
    pair = _pair(x,y)
    return tuple(min(1000,round(v/grid)*grid) for v in pair) if grid else pair


def _near(mark, x, y, now=0., reduced=False, viewport=(1280,720)):
    p = mark.points
    if mark.aim:
        layout=placement(mark,*viewport)
        if layout is None:return False
        p=layout.normalized(*viewport)
    if mark.effect:
        px, py = location(mark, now, reduced)
        return math.hypot(x-px,y-py) <= max(40,mark.effect.size)
    if mark.tool in POINTS:
        return math.hypot(x-p[0],y-p[1]) <= 45
    if mark.tool in BOXES:
        return min(p[0],p[2])-6<=x<=max(p[0],p[2])+6 and min(p[1],p[3])-6<=y<=max(p[1],p[3])+6
    for i in range(0,len(p)-2,2):
        a,b,c,d = p[i:i+4]
        if mark.tool=="underline":
            b=d
        u,v=c-a,d-b
        t=max(0,min(1,((x-a)*u+(y-b)*v)/max(1,u*u+v*v)))
        if math.hypot(x-a-t*u,y-b-t*v)<=max(10,mark.width):
            return True
    return False


class MarkupBoard:
    """Operator-owned ink, separate temporary AI suggestions and local face state."""
    def __init__(self, *, clock=time.perf_counter, wall=time.time, continuous=False):
        self.clock,self.wall = clock,wall
        self.continuous=continuous is True
        self.ink = ()
        self.suggestions = ()
        self._undo = deque(maxlen=32)
        self._number = 0
        self.expression = Expression()
        self.avatar_at = (155,650)
        self.motion = CharacterMotion()
        self.character = CHARACTERS[0]
        self.visible = False
        self.reduced = False
        self._suggested_face = None
        self._face_until = 0.
        self._epoch = ""
        self._observed_epoch = ""
        self._cue_seq = {}
        self._seq_cue = {}
        self._bound = {}
        self._target_cutoff = None
        self.target_notice = ""
        self._through = 0
        self._cutoff = 0.
        self._cutoff_mono = 0.
        self.received = self.missed = 0
        self.closed = False
        self.dragging = False

    def _alive(self):
        if self.closed:
            raise ValueError("This markup session is closed.")

    @property
    def listening(self):
        return bool(self._epoch)

    def bind_target(self, reference, binding, *, surface, viewport):
        """Pin an admitted temporary shape to a current local observation, once."""
        self._alive()
        self.prune()
        mark = current_mark(target_ref(reference), self.suggestions)
        if (not self.listening or self.dragging or mark is None or "@" not in reference
                or mark.tool not in SHAPES or type(binding) is not Binding):
            raise ValueError("Select a current temporary shape and its revision.")
        row = binding.current()
        output = row.mapping.output
        if (row != binding.acquired or row.mapping.surface != surface
                or self._target_cutoff is None or not self._target_cutoff < row.sampled_at <= self.clock()
                or (output.right-output.left, output.bottom-output.top) != tuple(viewport)
                or row.normalized != mark.points or mark.key in self._bound):
            raise ValueError("Target, surface, or guide changed. Select it again.")
        self._bound[mark.key] = binding, row
        self.target_notice = ""

    def tracked_layouts(self, viewport):
        """Prune once so a receipt cannot mix a fresh target with an expired arrow."""
        arrows = self.arrow_layouts(viewport)
        targets = {m.cue_id: dict(self._bound[m.key][1].evidence(), mark_revision=m.revision)
                   for m in self.suggestions if m.key in self._bound}
        return targets, arrows

    def release_targets(self, reason):
        """Drop only native guides and their dependents. Never transfer a binding."""
        if self._bound:
            self.suggestions = tuple(m for m in self.suggestions if m.key not in self._bound)
            self._bound.clear()
            self.prune()
            self.target_notice = reason

    def _sync_bound(self):
        retained, current = [], {}
        notice = ""
        for mark in self.suggestions:
            if mark.key in self._bound:
                binding, _ = self._bound[mark.key]
                try:
                    if self.dragging:
                        raise TargetLost("Tracking released for user control.")
                    row = binding.current()
                    if mark.points != row.normalized:
                        if mark.revision >= 2048:
                            raise TargetLost("Guide revision limit reached. Select the target again.")
                        mark = replace(mark, points=row.normalized, revision=mark.revision+1)
                    current[mark.key] = binding, row
                except TargetLost as exc:
                    notice = str(exc)
                    continue
            retained.append(mark)
        self._bound = current
        self.suggestions = tuple(retained)
        return notice

    def prune(self):
        now = self.clock()
        self.suggestions = tuple(m for m in self.suggestions if m.expires>now)
        notice = self._sync_bound() if self._bound else ""
        if any(m.aim and m.aim.target for m in self.suggestions):
            active=[]
            for m in self.suggestions:
                if m.aim and m.aim.target:
                    m=follow_arrow(m,self.suggestions,now,self.reduced)
                    if m is None:
                        self.target_notice="Target gone. Its arrow was removed."
                        continue
                active.append(m)
            self.suggestions=tuple(active)
        if now>=self._face_until:
            self._suggested_face = None
        if self.motion.prune(self.suggestions,now):
            self.target_notice = "Target gone. Its tracking stopped."
        if notice:
            self.target_notice = notice

    def character_frame(self, viewport=(1280,720)):
        """Sample transient movement and eye direction without changing the operator anchor."""
        self.prune()
        return self.motion.sample(self.avatar_at,self._suggested_face or self.expression,
                                  self.suggestions,self.clock(),self.reduced,viewport)

    def expression_now(self):
        return self.character_frame(self.motion.viewport)[1]

    def arrow_layouts(self, viewport=(1280,720)):
        """Describe suggestion geometry for a supplied viewport without claiming display."""
        self.prune()
        result={}
        for m in self.suggestions:
            if not m.aim:continue
            layout=placement(m,*viewport)
            result[m.cue_id]=(dict(direction=layout.direction,shortened=layout.shortened,
                              points=[round(n,3) for n in layout.normalized(*viewport)])
                              if layout else None)
        return result

    def marks(self):
        self.prune()
        normal = tuple(m for m in self.ink if m.tool not in COVERS)+self.suggestions
        return (tuple(m for m in normal if not animated(m))+tuple(m for m in normal if animated(m))+
                tuple(m for m in self.ink if m.tool in COVERS))

    def _local(self, ink):
        self._alive()
        if self.ink != ink:
            self._undo.append(self.ink)
            self.ink = ink
            return True
        return False

    def draw(self, tool, coords, *, color="Mint", width=4, grid=0, padding=0, motion="still",
             tint=False, angle=0, size=0, viewport=(1280,720)):
        self._alive()
        if tool not in TOOLS or type(coords) not in (list, tuple):
            raise ValueError("Choose an available tool and color.")
        color=_color(color,rainbow=tool in CORNERS or tool in STYLES)
        padding=_integer(padding,0,48)
        angle=_integer(angle,-360,360)%360
        if size!=0 or type(size) is not int:
            size=_integer(size,12,120)
        if (type(tint) is not bool or motion not in MOTIONS or tool not in FRAMES and (padding or tint)
                or tool not in CORNERS and (angle or size or motion!="still")):
            raise ValueError("Choose a supported frame style.")
        width = _integer(width,1,16)
        n = len(coords)
        if tool=="smart_arrow":
            if n not in (2,4):raise ValueError("Click a point or drag around the target.")
            points=tuple(v for i in range(0,n,2) for v in snap(*coords[i:i+2],grid))
            mode="point" if n==2 else "rect"
            return self._guide(arrow_args([mode,*points,"auto",42 if n==2 else 16,114,color,width],
                                          _integer,_color,LOOKS))
        if tool in STYLES:
            if n not in (2,4):
                raise ValueError("Use one pointer location or two travel endpoints.")
            values = tuple(v for i in range(0,n,2) for v in snap(*coords[i:i+2],grid))
            return self.stamp(tool, (*values[:2],STYLES[tool][0],color,48,72,4,0,*values[2:]))
        if (n%2 or (n!=2 if tool in POINTS+("erase",) else
                    not 4<=n<=1024 if tool=="pen" else n!=4)):
            raise ValueError("Use one point, a start and end, or a path of at most 512 points.")
        points = tuple(v for i in range(0,n,2) for v in snap(*coords[i:i+2],grid))
        if tool=="erase":
            for m in reversed(self.marks()):
                if _near(m,*points,self.clock(),self.reduced,viewport):
                    if m.expires is not None:
                        self.suggestions = tuple(x for x in self.suggestions if x.key!=m.key)
                        return True
                    return self._local(tuple(x for x in self.ink if x.key!=m.key))
            return False
        if len(self.ink)>=96:
            raise ValueError("The local layer contains 96 marks. Undo or erase a mark.")
        if n==4 and (points[:2]==points[2:] or tool in BOXES and
                     (points[0]==points[2] or points[1]==points[3])):
            raise ValueError("Drag farther to create a visible mark.")
        self._number+=1
        mark=Ink(self._number,tool,points,color,width)
        if tool in CORNERS:
            mark=replace(mark,padding=padding,motion=motion,opacity=12 if tint else 0,
                         started=self.clock(),angle=angle,size=size or (48 if tool=="corner" else 0))
        return self._local(self.ink+(mark,))

    def _guide(self,args):
        if len(self.ink)>=96:raise ValueError("The local layer contains 96 marks.")
        mark=guide_ink(self._number+1,args)
        self._number+=1
        return self._local(self.ink+(mark,))

    def stamp(self, name, args):
        self._alive()
        if name not in STYLES:
            raise ValueError("Choose a pointer type.")
        values = _effect_args(name, args)
        if len(self.ink)>=96 or sum(m.effect is not None for m in self.ink)>=8:
            raise ValueError("Up to 8 local pointers and 96 marks. Erase one before adding more.")
        self._number+=1
        return self._local(self.ink+(pointer_ink(self._number,name,values,self.clock()),))

    def pick(self,x,y,viewport=(1280,720)):
        """Pick only operator ink. The user can still erase a suggestion directly."""
        return next((m for m in reversed(self.marks()) if m.expires is None and
                     (_near(m,x,y,self.clock(),self.reduced,viewport) or
                      any(math.dist(p,(x,y))<=22 for p in handles(m,viewport)))),None)

    def edit(self, original, replacement):
        """One undo step for a complete drag or style change on a current local mark."""
        self.control()
        if (original not in self.ink or original.expires is not None or
                replacement.key!=original.key or replacement.tool!=original.tool or
                replacement.expires is not None or replacement.cue_id or
                replacement.revision!=original.revision+1):
            raise ValueError("Select a current local mark first.")
        return self._local(tuple(replacement if m==original else m for m in self.ink))

    def restyle(self, mark, properties):
        style=_properties(json.dumps(properties),create=False)
        changed=revised(mark,style,self.clock())
        self.edit(mark,changed)
        return changed

    def _revise(self, target, revision, raw):
        mark=current_mark(target,self.suggestions)
        now=self.clock()
        if not mark or mark.revision!=revision or mark.expires<=now:
            return False
        if mark.key in self._bound and ("points" in json.loads(raw) or mark.revision >= 2048):
            self.target_notice = "The source owns this guide's position."
            return False
        try:
            changed=revised(mark,raw,now)
        except ValueError:
            return False
        self.suggestions=tuple(changed if m is mark else m for m in self.suggestions)
        return True

    def _dismiss(self, reference):
        self.prune()
        mark=current_mark(reference,self.suggestions)
        if mark is None:
            return False
        self.suggestions=tuple(m for m in self.suggestions if m is not mark)
        self.prune()
        return True

    def _slide(self, reference, x, y, milliseconds):
        """Retarget the same pointer in place, starting at its sampled position."""
        mark=current_mark(reference,self.suggestions)
        now=self.clock()
        if not mark or not mark.effect or now+milliseconds/1000.>mark.expires:
            return False
        start=location(mark,now,self.reduced)
        effect=replace(mark.effect,travel_start=now,travel_ms=milliseconds)
        changed=replace(mark,points=(*start,x,y),effect=effect,revision=mark.revision+1)
        self.suggestions=tuple(changed if m is mark else m for m in self.suggestions)
        return True

    def _motion(self, action, args, until, *, local, repeat=False, frame_at=None):
        self.prune()
        pose=self._suggested_face or self.expression
        if not self.motion.offer(action,args,self.avatar_at,pose,self.suggestions,
                                 self.clock(),until,self.reduced,local=local,repeat=repeat,
                                 frame_at=frame_at):
            self.target_notice="Skipped. Check the current mark, revision and operator control."
            return False
        self.target_notice=""
        if action in ("look_at","point_at") and self._suggested_face:
            # A prior AI direction must not reappear on loss of this target.
            # Preserve the face and restore the operator's direction on release.
            self._suggested_face=replace(self.expression,face=self._suggested_face.face)
        return True

    def undo(self):
        self._alive()
        if self._undo:
            self.ink = self._undo.pop()
            return True
        return False

    def clear(self):
        self._alive()
        self.disarm()
        return self._local(())

    def control(self, *, preserve_local=False):
        """User input fences older offers, including arrivals during a drag."""
        self._alive()
        self._cutoff = max(self._cutoff,self.wall())
        self._cutoff_mono = self.clock()
        self._target_cutoff = self._cutoff_mono
        self._suggested_face = None
        self.target_notice = ""
        self.motion.clear(preserve_local=preserve_local)
        self.release_targets("Tracking released for user control.")

    def place(self,x,y):
        self.control()
        self.avatar_at = _pair(x,y)

    def show_character(self, show):
        self.control()
        if type(show) is not bool:
            raise ValueError("Choose a visibility state.")
        self.visible = show

    @staticmethod
    def _pose(prior, action, args):
        if action=="face_set":
            return replace(prior, face=args[0])
        return replace(prior, gaze=args[0], pointing=action=="point")

    def local_command(self, name, *values):
        _, action, args = parse_cue(("local",name,*values))
        if action in MOTION_ACTIONS:
            self._alive()
            if not self._motion(action,args,self.clock()+5.,local=True):
                raise ValueError("Choose an unambiguous current mark and revision, or a fixed point.")
            self._cutoff=max(self._cutoff,self.wall())
            return
        if action in ("dismiss","slide"):
            self._alive()
            applied=self._dismiss(args[0]) if action=="dismiss" else self._slide(*args)
            if not applied:
                raise ValueError("The mark is missing, ambiguous or changed.")
            self._cutoff=max(self._cutoff,self.wall())
            return
        self.control(preserve_local=action in ("look","point","face_set"))
        if action in ("look","point","face_set"):
            if action!="face_set":self.motion.watch=None
            self.expression = self._pose(self.expression, action, args)
        elif action=="undo":
            self.undo()
        elif action=="erase":
            self.clear()
        elif action in STYLES:
            self.stamp(action,args)
        elif action=="smart_arrow":
            self._guide(args)
        elif action=="shape":
            if len(self.ink)>=96:
                raise ValueError("The local layer contains 96 marks.")
            self._number+=1
            self._local((*self.ink,shape_ink(self._number,args[0],now=self.clock())))
        elif action=="corner":
            self.draw(action,args[:2],angle=args[2],size=args[3])
        elif action=="revise":
            raise ValueError("Use Select on the pad for local edits.")
        elif action in ("highlighter",*ARROWS):
            self.draw(action,args[:4],color=args[4],width=args[5])
        else:
            self.draw(action,args)

    def _validate(self, snapshot):
        epoch,through,rows=CueMailbox.validate(snapshot)
        if epoch==self._observed_epoch:
            if through<self._through:
                raise ValueError("The runtime changed. Enable cues again to join the new session.")
            if any(self._cue_seq.get(key,seq)!=seq or self._seq_cue.get(seq,key)!=key
                   for seq,_,key,_,_ in rows):
                raise ValueError("Reused visual cue ID. Enable cues again with a fresh feed.")
        return epoch,through,rows

    def _remember(self, rows):
        # Up to 2,048 short IDs per epoch. Forget the bodies, keep the binding.
        for seq,_,key,_,_ in rows:
            self._cue_seq[key]=seq
            self._seq_cue[seq]=key

    def arm(self, snapshot):
        self._alive()
        self.disarm()
        epoch, through, rows = self._validate(snapshot)
        if epoch!=self._observed_epoch:
            self._cue_seq.clear()
            self._seq_cue.clear()
            self._observed_epoch=epoch
        self._remember(rows)
        self._epoch,self._through = epoch,through
        self._cutoff = self.wall()
        self._target_cutoff = self.clock()

    def disarm(self):
        self._bound.clear()
        self._target_cutoff = None
        self.motion.clear()
        self.target_notice = ""
        self._epoch = ""
        self.suggestions = ()
        self._suggested_face = None

    def consume(self,snapshot,*,hold_ms=None):
        """Only fresh, post-arm, single-epoch cues. Fail closed on sequence gaps."""
        if not self.listening or self.closed:
            return 0
        try:
            epoch,through,rows = self._validate(snapshot)
        except ValueError:
            self.disarm()
            raise
        if self._epoch!=epoch:
            self.disarm()
            raise ValueError("The runtime changed. Enable cues again to join the new session.")
        unseen = [r for r in rows if r[0]>self._through]
        if hold_ms is not None:
            if not self.continuous or len(unseen)!=1:
                raise ValueError("Long playback requires one new cue on an opted-in controller.")
            validate_hold(unseen[0][3],unseen[0][4],hold_ms)
        if len(unseen)!=through-self._through:
            self.missed+=through-self._through-len(unseen)
            self.disarm()
            raise ValueError("Visual cues expired or were missed. Re-enable to resume from now.")
        self._remember(unseen)
        self.prune()
        count = 0
        for seq,issued,cue_id,action,args in unseen:
            self._through = seq
            age = self.wall()-issued
            if self.dragging or issued<=self._cutoff or not 0<=age<WINDOW:
                self.missed+=1
                continue
            lifetime = hold_ms/1000.-age if hold_ms else min(5., WINDOW-age)
            if lifetime<=0:
                self.missed+=1
                continue
            until = self.clock() + lifetime
            if action in MOTION_ACTIONS:
                if not self.visible or not self._motion(action,args,until,local=False,repeat=bool(hold_ms)):
                    self.missed+=1
                    continue
            elif action in ("look","face_set","point"):
                if not self.visible or (action!="face_set" and self.motion.watch and self.motion.watch.local):
                    self.missed+=1
                    continue
                if action!="face_set":self.motion.watch=None
                self._suggested_face = self._pose(self._suggested_face or self.expression, action, args)
                self._face_until = until
            elif action=="undo":
                self.suggestions=self.suggestions[:-1]
            elif action=="erase":
                self.suggestions=()
            elif action=="dismiss":
                if not self._dismiss(args[0]):
                    self.target_notice="Dismiss skipped. The mark is missing or changed."
                    self.missed+=1
                    continue
            elif action=="slide":
                if not self._slide(*args):
                    self.target_notice="Slide skipped. Check the pointer revision and remaining time."
                    self.missed+=1
                    continue
            elif action=="revise":
                if not self._revise(*args):
                    self.missed+=1
                    continue
            else:
                self._number+=1
                if action in STYLES:
                    mark=pointer_ink(self._number,action,args,self.clock(),until,cue_id)
                elif action=="smart_arrow":
                    mark=guide_ink(self._number,args,until,cue_id,self.suggestions)
                    if mark is None or (mark.aim.target and len(self.suggestions)==8
                                       and self.suggestions[0].key==mark.aim.target.key):
                        self.target_notice="Arrow skipped. Choose a current point, rectangle or pointer."
                        self.missed+=1
                        continue
                elif action=="shape":
                    mark=shape_ink(self._number,args[0],until,cue_id,self.clock())
                elif action=="heart":
                    mark=Ink(self._number,action,args,"Pink",4,until,cue_id=cue_id,
                             fill="Pink",opacity=12,motion="draw",started=self.clock())
                elif action=="corner":
                    mark=Ink(self._number,action,args[:2],"Sky",3,until,cue_id=cue_id,
                             started=self.clock(),angle=args[2],size=args[3])
                elif action in ("highlighter",*ARROWS):
                    mark=Ink(self._number,action,args[:4],args[4],args[5],until,cue_id=cue_id)
                else:
                    mark=Ink(self._number,action,args,"Gold",4,until,cue_id=cue_id)
                self.suggestions=(*self.suggestions[-7:],mark)
            self.received+=1
            count+=1
        self.prune()
        return count

    def close(self):
        self.disarm()
        self._cue_seq.clear()
        self._seq_cue.clear()
        self.closed=True
        self.ink=()
        self._undo.clear()
        self.visible=self.dragging=False
