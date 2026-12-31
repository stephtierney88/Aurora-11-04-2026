"""Small procedural sprites and mark effects. Draw only into the supplied surface."""
from __future__ import annotations

from dataclasses import dataclass
import colorsys
import math

STYLES = {
    "glove": ("stick", "tap", "wave", "thumb", "peace", "pinch"),
    "pointer": ("arrow", "chevron", "wand", "cursor", "flag", "quill"),
    "scope": ("orbit", "cross", "diamond"),
    "pulse": ("ripple", "beacon", "radar", "dot", "trail", "comet", "arc", "sweep"),
    "cloud": ("mist", "spray", "glow", "fireflies"),
}
DARK = "#09152b"
LIGHT = "#fffdf2"
SHADOW = "#bad7ef"
GOLD = "#ffca64"
FPS = 12
PARTICLES = 320
TRACES = ("trail", "comet", "arc", "sweep")


@dataclass(frozen=True)
class Effect:
    style: str
    size: int
    power: int
    rate: int
    angle: int
    start: float
    travel_start: float = 0.
    travel_ms: int = 0

    def elapsed(self, now, reduced):
        if reduced:
            return 0.
        return max(0., now - self.start) * self.rate / 4


def _progress(effect, now, reduced):
    if reduced:
        return 1.
    if effect.travel_ms:
        t = max(0.,min(1.,(now-effect.travel_start)*1000/effect.travel_ms))
    else:
        t = min(1., effect.elapsed(now, False) / 1.6)
    return t*t*(3-2*t)


def trace_point(ink,k):
    """Use a common 1280×720 reference plane for head, trail, gaze and attached marks."""
    x,y,*end=ink.points
    if not end or k<=0:return x,y
    if k>=1:return tuple(end)
    if ink.effect.style in ("arc","sweep"):
        # Positive angles turn counterclockwise. Limit the sagitta when the
        # bend would leave the pad. The whole arc stays inside the chord's
        # translated bounding rectangle, including the two original endpoints.
        dx,dy=(end[0]-x)*1.28,(end[1]-y)*.72
        angle=ink.effect.angle%360 or 90
        sign=1 if angle<=180 else -1
        theta=math.radians(min(angle,360-angle))
        ratio=math.tan(theta/4)
        for a,b,normal in ((x,end[0],-sign*dy/1.28),(y,end[1],sign*dx/.72)):
            if normal:
                room=1000-max(a,b) if normal>0 else min(a,b)
                ratio=min(ratio,2*max(0.,room)/abs(normal))
        if ratio>1e-6:
            theta=sign*4*math.atan(ratio)
            a=(.5-k)*theta
            den=2*math.sin(theta/2)
            along=.5-math.sin(a)/den
            side=(math.cos(a)-math.cos(theta/2))/den
            return x+(dx*along-dy*side)/1.28,y+(dy*along+dx*side)/.72
    return x+(end[0]-x)*k, y+(end[1]-y)*k


def location(ink, now, reduced):
    """Smooth travel to the specified endpoint, then stay there until expiry."""
    if len(ink.points)==2:return ink.points
    return trace_point(ink,_progress(ink.effect,now,reduced))


def animated(mark):
    return bool(mark.effect or mark.motion!="still" or mark.color=="Rainbow")


def rainbow(phase):
    rgb=colorsys.hsv_to_rgb((.53+phase*.24)%1,.69,1.)
    return "#"+"".join(f"{round(v*255):02x}" for v in rgb)


def tint(a, b, weight):
    return "#" + "".join(f"{round(int(a[i:i+2],16)*(1-weight)+int(b[i:i+2],16)*weight):02x}"
                         for i in (1, 3, 5))


class Brush:
    """Local 2D transforms with a single target anchor and bounded stroke widths."""
    def __init__(self, canvas, x, y, size, angle, color, tags):
        self.canvas, self.x, self.y = canvas, x, y
        self.size, self.color, self.tags = size, color, tags
        self.dx = math.cos(math.radians(angle))
        self.dy = -math.sin(math.radians(angle))

    def point(self, a, b):
        return self.x+self.size*(a*self.dx-b*self.dy), self.y+self.size*(a*self.dy+b*self.dx)

    def path(self, points):
        return [v for pair in points for v in self.point(*pair)]

    def line(self, points, paint, width, *, curve=False):
        self.canvas.create_line(*self.path(points), fill=paint, width=max(1., width*self.size),
                                capstyle="round", joinstyle="round", smooth=curve, tags=self.tags)

    def fill(self, points, paint, outline=DARK, *, curve=False):
        self.canvas.create_polygon(*self.path(points), smooth=curve, fill=paint, outline=outline,
                                   width=max(1., self.size*.048), tags=self.tags)

    def dot(self, a, b, radius, paint, edge="", width=.045, stipple=None):
        x, y = self.point(a, b)
        r = max(.65, radius*self.size)
        self.canvas.create_oval(x-r, y-r, x+r, y+r, fill=paint, outline=edge,
                                width=max(1., width*self.size), stipple=stipple, tags=self.tags)

    def star(self, x, y, r, color):
        self.fill([(x-r,y), (x-r*.19,y-r*.2), (x,y-r), (x+r*.22,y-r*.2),
                   (x+r,y), (x+r*.22,y+r*.19), (x,y+r), (x-r*.2,y+r*.19)], color, "")


def _glove(p, kind, beat, power):
    """Articulate palm, thumb and fingers around the cuff. Stick points at the target."""
    swing = math.sin(beat)
    tap = .10*(1-swing)*power if kind == "tap" else 0
    if kind == "stick":
        for color, width in ((DARK, .19), (GOLD, .105)):
            p.line([(-1.35,.20), (-2.36,.70)], color, width)
        p.dot(-2.37,.70,.122,p.color,DARK)
    # Each path begins in the palm. Draw the silhouette under all fingers first.
    fingers = [
        [(-.82,-.09), (-.55,-.14), (-.11-tap,-.02)],
        [(-.68,.08), (-.39,.11), (-.49,.19)],
        [(-.71,.22), (-.44,.28), (-.56,.34)],
        [(-.78,.34), (-.58,.43), (-.71,.49)],
    ]
    thumb = [(-1.01,.00), (-.87,-.31), (-.61,-.29)]
    if kind == "wave":
        for i, length in enumerate((.19,.10,.16,.28)):
            fingers[i] = [(-.83, -.10+i*.155), (-.52, -.20+i*.21),
                          (-length, -.34+i*.30 + .05*math.sin(beat-i*.8)*power)]
        thumb = [(-1,.05), (-.96,-.29), (-.80,-.53)]
    elif kind == "thumb":
        fingers[0] = [(-.90,-.10), (-.50,-.09), (-.52,-.02)]
        thumb = [(-1.02,.00), (-.87,-.26), (-.86,-.58-.07*power*swing)]
    elif kind == "peace":
        fingers[0][-1] = (-.16,-.42)
        fingers[1] = [(-.76,.05),(-.38,.10),(-.115,.16)]
    elif kind == "pinch":
        fingers[0] = [(-.91,-.11),(-.5,-.48),(-.19,-.22-.10*power*swing)]
        thumb = [(-.94,.04),(-.60,.35),(-.18,.06+.10*power*swing)]
    palm = [(-1.18,-.17),(-.91,-.30),(-.52,-.19),(-.45,.12),(-.49,.50),
            (-.82,.58),(-1.15,.43),(-1.26,.18)]
    p.fill(palm, SHADOW, curve=True)
    for finger in fingers:
        p.line(finger, DARK, .285, curve=True)
    p.line(thumb,DARK,.38 if kind=="thumb" else .285,curve=True)
    for finger in reversed(fingers):
        p.line(finger, SHADOW, .202, curve=True)
        p.line([(a,b-.026) for a,b in finger], LIGHT, .146, curve=True)
    p.fill([(-1.13,-.13),(-.92,-.23),(-.62,-.18),(-.55,.07),(-.7,.39),
            (-1.09,.35),(-1.22,.12)], LIGHT, "", curve=True)
    for i in range(3):
        p.line([(-1.02,.025+i*.1),(-.82,.00+i*.105)], "#809ebc", .029)
    p.line(thumb, LIGHT, .285 if kind=="thumb" else .19, curve=True)
    if kind=="thumb":
        p.line([(-.75,-.18),(-.59,-.27),(-.40,-.22)],SHADOW,.055,curve=True)
    p.fill([(-1.39,-.16),(-1.16,-.21),(-1.08,.48),(-1.34,.53)], p.color)
    p.dot(-1.235,.29,.055,GOLD,DARK,.023)
    if kind in ("wave", "thumb", "peace"):
        p.star(-.49,-.76,.11+.03*power*swing,GOLD)
        p.star(-.21,-.64,.052,LIGHT)
    if kind in ("stick","tap","pinch"):
        p.dot(0,0,.045,p.color,DARK,.018)
        for dy in (-1, 0, 1):
            p.line([(.12,.11*dy),(.235+.05*swing*power,.23*dy)],p.color,.046)


def _pointer(p, kind, beat, power):
    offset = (.5+.5*math.cos(beat))*power*.18
    if kind == "arrow":
        p.fill([(-offset,0),(-.99-offset,-.46),(-.76-offset,0),(-.99-offset,.46)],p.color)
        p.line([(-.71-offset,-.21),(-.29-offset,-.035)],LIGHT,.047)
        p.dot(0,0,.05,LIGHT,DARK)
    elif kind == "chevron":
        for i in (0,1):
            x = -.44*i-offset
            for c, width in ((DARK,.22),(p.color if i==0 else LIGHT,.125)):
                p.line([(x-.32,-.34),(x,0),(x-.32,.34)],c,width)
    elif kind=="cursor":
        p.fill([(0,0),(-.26,1.04),(-.54,.71),(-.98,1.16),(-1.19,.94),
                (-.73,.51),(-1.08,.24)],LIGHT)
        p.fill([(-.14,.13),(-.32,.80),(-.53,.57),(-.83,.27)],p.color,"")
        if offset>.09:
            p.line([(.13,-.13),(.28,-.28)],p.color,.05)
            p.line([(.18,.08),(.37,.12)],p.color,.05)
    elif kind=="flag":
        p.line([(0,0),(0,-1.24)],DARK,.13)
        p.line([(0,0),(0,-1.24)],LIGHT,.058)
        p.fill([(-.025,-1.17),(-.47,-1.04+offset),(-.89,-1.13+offset),
                (-.73,-.84+offset),(-.92,-.56+offset),(-.47,-.47+offset),(-.025,-.59)],p.color)
        p.dot(0,0,.095,p.color,DARK)
    elif kind=="quill":
        p.fill([(0,0),(-.18,-.35),(-.67,-.91),(-1.37,-1.13),(-1.20,-.55),
                (-.9,-.52),(-1.03,-.35),(-.64,-.21)],p.color)
        p.line([(0,0),(-.56,-.53),(-1.15,-.92)],LIGHT,.043,curve=True)
        p.dot(0,0,.05+offset*.36,GOLD,DARK)
    else:
        for c, width in ((DARK,.21),(p.color,.12)):
            p.line([(-1.21,.54),(-.21,.085)],c,width)
        p.star(0,0,.30+offset,GOLD)
        p.star(0,0,.155,LIGHT)
        p.star(-.29,-.32,.075+offset*.3,p.color)


def _radial(p, kind, beat, power):
    u = beat / math.tau
    if kind == "diamond":
        for r, c in ((1.,DARK),(.87,p.color),(.55,LIGHT)):
            p.line([(r,0),(0,r),(-r,0),(0,-r),(r,0)],c,.05)
    elif kind in ("orbit", "cross"):
        p.dot(0,0,.58,"",DARK,.11)
        p.dot(0,0,.58,"",p.color,.052)
        for i in range(4):
            a = math.pi*i/2 + (beat*.31 if kind=="orbit" else 0)
            if kind == "orbit":
                path = [(.83*math.cos(a+j*.13),.83*math.sin(a+j*.13)) for j in range(7)]
            else:
                path = [(.32*math.cos(a),.32*math.sin(a)),(math.cos(a),math.sin(a))]
            p.line(path,DARK,.127)
            p.line(path,LIGHT if i==0 else p.color,.071)
    elif kind == "radar":
        for r in (.45,.87):
            p.dot(0,0,r,"",p.color,.04)
        for i in range(7):
            a = beat-i*.12
            p.line([(0,0),(.85*math.cos(a),.85*math.sin(a))],
                   tint(p.color,DARK,i*.12),.05)
    else:
        for i in range(2):
            f = (u+.5*i)%1.
            r = .22+f*.78
            p.dot(0,0,r,"",DARK,.1*(1-f)+.035)
            p.dot(0,0,r,"",tint(p.color,LIGHT,(1-f)*.43),.07*(1-f)*power+.023)
        if kind=="beacon":
            p.fill([(-.29,-.90),(.29,-.90),(0,-.30-.07*math.sin(beat))],p.color)
    p.dot(0,0,.095+.037*power*math.sin(beat),LIGHT,DARK,.055)


def _cloud(p, kind, beat, power, budget):
    """Deterministic particles. Vary the falloff without sampling pixels underneath."""
    n = min(budget, 16+round((85 if kind=="spray" else 46)*power))
    if kind in ("mist","glow"):
        for j in range(14,0,-1):
            r = (.31+j*.009)*(.79+.25*power+.14*math.sin(beat*.83+j))
            a = j*2.4+beat*.24
            orbit = .037*j
            p.dot(orbit*math.cos(a),orbit*math.sin(a)*.77,r,tint(p.color,LIGHT,(14-j)*.021),
                  stipple="gray12" if j>7 else "gray25")
    for i in range(n):
        seed = (i*.754877666 + i*i*.321573)%1.
        a = i*2.399963+beat*(.18+seed*.25)
        r = (.22*seed+.86)*math.sqrt((i+.5)/n)
        color = LIGHT if i%9==0 else tint(p.color,LIGHT,(1-r)*.4)
        x, y = r*math.cos(a),r*math.sin(a)
        if kind == "spray":
            f = (i*.618+beat/7*(1+.28*seed))%1.
            x,y = -1.52*f, (2*seed-1)*(.09+.54*f)+.06*math.sin(beat-6*f)
        if kind == "fireflies" and i%4==0:
            p.star(x,y,.045+.063*(.5+.5*math.sin(beat+i)), color)
        else:
            radius = (.047 if kind=="mist" else .035)*(.65+.65*power)*(1-seed*.6)
            p.dot(x,y,radius,color,stipple="gray50" if kind=="mist" else None)
    if kind=="glow":
        p.star(0,0,.40+.08*math.sin(beat),p.color)
        p.star(0,0,.22,LIGHT)
    p.dot(0,0,.064,LIGHT,p.color,.035)


def particle_share(marks, extra=0):
    """Bound the total number of moving specks without evicting any pointer."""
    return PARTICLES // max(1,extra+sum(m.tool=="cloud" or (m.effect is not None and m.effect.style in TRACES)
                                for m in marks))


def _trace(p,ink,w,h,now,reduced,power,beat,budget):
    """Reconstruct the visible stroke from elapsed time. Never accumulate a frame history."""
    style=ink.effect.style
    if not reduced and len(ink.points)==4 and style in TRACES:
        end=_progress(ink.effect,now,False)
        start=_progress(ink.effect,now-.65,False) if style=="comet" else 0.
        count=min(budget,48,max(2,round((end-start)*42)))
        if end>start and count>=2:
            points=[trace_point(ink,start+(end-start)*i/count) for i in range(count+1)]
            xy=[(x*w/1000,y*h/1000) for x,y in points]
            if style=="sweep":
                for weight,paint in ((.135,DARK),(.07,p.color)):
                    p.canvas.create_line(*(v for a in xy for v in a),fill=paint,
                                         width=max(1,round(p.size*weight)),tags=p.tags)
            else:
                for i,(x,y) in enumerate(xy[:-1]):
                    strength=(i+1)/count if style=="comet" else .64
                    size=max(.8,p.size*(.025+.075*power)*strength)
                    shade=tint(DARK,p.color,.28+.72*strength)
                    p.canvas.create_oval(x-size,y-size,x+size,y+size,fill=shade,outline="",tags=p.tags)
    # Keep the tip readable even when the trail has expired or no end was given.
    z=.5+.5*math.sin(beat)
    if style=="comet":p.star(0,0,.48,p.color)
    elif style=="arc":p.line([(-.4,0),(0,-.4),(.4,0),(0,.4),(-.4,0)],p.color,.045)
    elif style=="trail":
        for x in (-.52,-.37):p.dot(x,0,.048,p.color)
    elif style=="sweep":p.dot(0,0,.44,"",p.color,.04)
    p.dot(0,0,.24+.09*z*power,p.color,DARK,.048)
    p.dot(0,0,.09+.04*z*power,LIGHT)
    p.dot(0,0,.51+.26*z*power,"",p.color,.04)


def paint_effect(canvas, ink, w, h, scale, now, reduced, color, tags, *, budget=PARTICLES):
    effect = ink.effect
    x, y = location(ink, now, reduced)
    phase = effect.elapsed(now, reduced)
    if color=="Rainbow":
        color=rainbow(phase)
    beat = phase*math.tau*.88
    power = effect.power / 100
    angle = effect.angle
    if effect.style == "wave":
        angle += 75 + math.sin(beat)*power*16
    elif effect.style == "peace":
        angle += 55
    pen = Brush(canvas, x*w/1000, y*h/1000, max(7, effect.size*scale), angle, color, tags)
    if ink.tool=="pulse" and (effect.style=="dot" or effect.style in TRACES):
        _trace(pen,ink,w,h,now,reduced,power,beat,budget)
        return
    if ink.tool=="cloud":
        _cloud(pen, effect.style, beat, power, budget)
        return
    painter = {"glove": _glove, "pointer": _pointer}.get(ink.tool, _radial)
    painter(pen, effect.style, beat, power)


def frost(canvas, bounds, tint_color, strength, tags):
    """An opaque faceted cover. No capture, pixel sampling or redaction promise."""
    x1, y1, x2, y2 = bounds
    x1, x2 = sorted((x1, x2))
    y1, y2 = sorted((y1, y2))
    canvas.create_rectangle(x1, y1, x2, y2, fill=DARK, outline=DARK, tags=tags)
    n = max(3, 12-strength//2)
    step = (x2-x1)/n
    for i in range(n):
        a = x1+i*step
        mid = y1+(.25+.48*((i*.618)%1))*(y2-y1)
        col = tint(DARK,tint_color,.22+.12*((i*7)%3))
        canvas.create_polygon(a,y1,a+step,y1,a+step,y2,a,mid,fill=col,outline="",tags=tags)
        canvas.create_polygon(a,mid,a+step,y2,a,y2,fill=tint(col,LIGHT,.16),outline="",tags=tags)
