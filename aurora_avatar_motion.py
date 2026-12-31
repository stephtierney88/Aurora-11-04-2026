"""Two short, independent presentation tracks. Never moves a window or an input cursor."""
from __future__ import annotations

from dataclasses import dataclass, replace
import math
import re

from aurora_avatar_effects import location
import aurora_avatar_routes as routes


ACTIONS = ('look_at','point_at','release_gaze','move','stop_motion')
REACTIONS = {'nod':340,'bob':380,'jostle':320,'hop':480}
PATHS = ('orbit','triangle','figure8')
ANCHORS = ('center','top','bottom','left','right','tip')
FPS = 24


def target_ref(value):
    """A revision qualifies acquisition only. The cue ID itself never includes '@'."""
    if type(value) is not str or not re.fullmatch(r'[a-zA-Z0-9_-]{1,48}(?:@[1-9][0-9]{0,3})?',value):
        raise ValueError('Use a current mark ID or ID@revision.')
    if '@' in value and int(value.partition('@')[2])>2048:
        raise ValueError('Choose a mark revision between 1 and 2048.')
    return value


def current_mark(reference, marks):
    """Resolve one exact suggestion. Never break ties by position or arrival order."""
    name, _, revision = reference.partition('@')
    matches = [m for m in marks if m.cue_id == name]
    if len(matches)!=1 or revision and matches[0].revision!=int(revision):
        return None
    return matches[0]


def motion_args(action, values, integer):
    """Normalize omitted defaults before mailbox duplicate checks and snapshot validation."""
    if action in ('release_gaze','stop_motion') and not values:
        return ()
    if action in ('look_at','point_at'):
        if len(values)==1 or len(values)==2 and values[1] in ANCHORS:
            return target_ref(values[0]),values[1] if len(values)==2 else 'center'
        if len(values)==2:
            return integer(values[0]),integer(values[1])
        raise ValueError('Use a mark ID with optional anchor, or two coordinates.')
    if action=='move' and values and type(values[0]) is str:
        kind,*args=values
        if kind=='route':
            return routes.wire(args, integer)
        if kind in REACTIONS and len(args)<=1:
            return kind,integer(args[0] if args else REACTIONS[kind],200,1600)
        if kind=='glide' and len(args) in (2,3):
            return kind,integer(args[0]),integer(args[1]),integer(args[2] if len(args)==3 else 650,250,3500)
        if kind=='swoop' and 2<=len(args)<=6:
            ms,bend,drift,seed=(*args[2:], *(1100,-54,7,0)[len(args)-2:])
            return (kind,integer(args[0]),integer(args[1]),integer(ms,350,3500),
                    integer(bend,-180,180),integer(drift,0,24),integer(seed,0,9999))
        if kind=='hover' and len(args)<=5:
            height,rate,drift,seed,ms=(*args, *(7,8,2,0,3000)[len(args):])
            return (kind,integer(height,0,24),integer(rate,1,20),integer(drift,0,12),
                    integer(seed,0,9999),integer(ms,500,4000))
        if kind in PATHS:
            # Named and coordinate centers have disjoint arities on the wire.
            if len(args) in (2,3):
                return (kind,target_ref(args[0]),integer(args[1],24,240),
                        integer(args[2] if len(args)==3 else 2200,900,3800))
            if len(args)==4:
                return kind,integer(args[0]),integer(args[1]),integer(args[2],24,240),integer(args[3],900,3800)
    raise ValueError('Choose nod, bob, jostle, hop, glide, swoop, hover, orbit, triangle or figure8 with a bounded duration.')


def smooth(t):
    t=max(0.,min(1.,t))
    return t*t*(3.-2.*t)


def mix(a,b,t):
    return tuple(x+(y-x)*t for x,y in zip(a,b))


def drift_offset(t,seed):
    """Two smooth, bounded components. A sample never consumes random state."""
    phase=math.tau*((seed*.61803398875)%1.)
    return (.64*math.sin(3.1*t+phase)+.36*math.sin(6.3*t+2*phase),
            .57*math.cos(2.7*t+phase)+.43*math.sin(5.1*t+3*phase))


def swoop_position(start,end,t,bend,drift,seed):
    """Ease along a chord with an offset along its normal, in physical drawing units."""
    if t<=0:return start
    if t>=1:return end
    dx,dy=end[0]-start[0],end[1]-start[1]
    distance=math.hypot(dx,dy)
    if distance==0:return end
    x,y=mix(start,end,smooth(t))
    nx,ny=drift_offset(1.8*t,seed)
    # The envelope and its first derivative vanish at takeoff and landing.
    envelope=(4*t*(1-t))**2
    arc=max(-.55*distance,min(.55*distance,bend))
    drift=min(.12*distance,drift)
    return (x+envelope*(-dy*arc/distance+drift*nx),
            y+envelope*(dx*arc/distance+drift*ny))


def hover_offset(seconds,height,rate,drift,seed):
    """Rate is tenths of a cycle per second. Returns an offset, never an input position."""
    nx,ny=drift_offset(seconds,seed)
    phase=math.tau*seconds*rate/10.
    return drift*nx,height*math.sin(phase)+drift*ny


@dataclass(frozen=True)
class Target:
    key: int
    name: str
    anchor: str
    point: tuple

    @classmethod
    def resolve(cls, args, marks):
        if type(args[0]) is int:
            return cls(0,'','fixed',tuple(args))
        mark=current_mark(args[0],marks)
        if mark is None:return None
        return cls(mark.key,mark.cue_id,args[1] if len(args)>1 else 'center',())

    def find(self, marks):
        mark=current_mark(self.name,marks)
        return mark if mark and mark.key==self.key else None

    def position(self, marks, now, reduced):
        if not self.key:return self.point
        m=self.find(marks)
        if m is None:return None
        if m.effect:return location(m,now,reduced)
        if len(m.points)==2:return m.points
        a,b,c,d=m.points
        x,y=(a+c)/2,(b+d)/2
        return {'center':(x,y),'top':(x,min(b,d)),'bottom':(x,max(b,d)),
                'left':(min(a,c),y),'right':(max(a,c),y),'tip':(c,d)}[self.anchor]


@dataclass(frozen=True)
class Watch:
    target: Target
    point: bool
    start: float
    until: float
    initial: float
    local: bool


@dataclass(frozen=True)
class Move:
    kind: str
    target: Target | None
    origin: tuple
    radius: int
    side: int
    start: float
    duration: float
    until: float
    local: bool
    repeat: bool = False
    flight: tuple = ()

    def position(self, marks, home, viewport, now, reduced):
        if reduced or now>=self.until:return home
        w,h=viewport
        unit=min(w/1280,h/720)
        dx,dy=unit*1000/w,unit*1000/h
        elapsed=max(0.,(now-self.start)/self.duration)
        t=min(1.,elapsed)
        center=self.target.position(marks,now,reduced) if self.target else None
        if self.target and center is None:return home
        a,b=self.origin
        if self.kind=='route':
            route=self.flight[0]
            x,y=route.plan(self.origin,route.viewport or viewport).position(t,route.pace)
        elif self.kind=='glide':
            x,y=mix(self.origin,center,smooth(t))
        elif self.kind=='swoop':
            start=(a/dx,b/dy)
            end=(center[0]/dx,center[1]/dy)
            px,py=swoop_position(start,end,t,*self.flight)
            x,y=px*dx,py*dy
        elif self.kind=='hover':
            px,py=hover_offset(t*self.duration,*self.flight)
            envelope=smooth(t/.2)*smooth((1-t)/.2)
            x,y=a+px*dx*envelope,b+py*dy*envelope
        elif self.kind in PATHS:
            # Approach the near side first, complete one circuit and settle there.
            # Scaling both axes in display pixels preserves a circle on wide pads.
            side=self.side
            # Repeated orbits approach once and keep their phase across laps.
            u=max(0.,elapsed-.20)%1. if self.repeat else smooth((t-.20)/.8)
            theta=math.tau*u
            if self.kind=='triangle':
                vertices=((1.,0.),(-.5,-.8660254),(-.5,.8660254),(1.,0.))
                j=min(2,int(3*u))
                px,py=mix(vertices[j],vertices[j+1],smooth(3*u-j))
            elif self.kind=='figure8':
                px,py=math.cos(theta),.5*math.sin(2*theta)
            else:px,py=math.cos(theta),-math.sin(theta)
            end=(center[0]+side*self.radius*dx*px,center[1]+self.radius*dy*py)
            x,y=mix(self.origin,end,smooth(t/.20))
        else:
            x,y=a,b
            # Start and finish at rest. No task or gesture is queued after this.
            if self.kind=='nod':y+=dy*8*math.sin(math.pi*t)**2
            elif self.kind=='hop':y-=dy*37*4*t*(1-t)
            elif self.kind=='bob':y-=dy*8*math.sin(math.tau*t)**2
            elif self.kind=='jostle':x+=dx*7*math.sin(4*math.pi*t)*math.sin(math.pi*t)
        margin_x,margin_y=min(500,60*dx),min(500,54*dy)
        pos=(max(margin_x,min(1000-margin_x,x)),max(margin_y,min(1000-margin_y,y)))
        # Expiring suggestions never change the operator's home position.
        if (self.kind in REACTIONS or self.kind=='hover') and self.origin==home:return pos
        return mix(home,pos,smooth((self.until-now)/.30))


class CharacterMotion:
    """A temporary gaze and a movement share no implicit authority over each other."""
    def __init__(self):
        self.watch=None
        self.move=None
        # Remember geometry only. A redirect resamples at its own clock instant.
        self.viewport=(1280,720)

    def clear(self, *, preserve_local=False):
        if not preserve_local or not self.watch or not self.watch.local:self.watch=None
        if not preserve_local or not self.move or not self.move.local:self.move=None

    def prune(self, marks, now):
        lost=False
        for key in ('watch','move'):
            track=getattr(self,key)
            if not track:continue
            missing=bool(track.target and track.target.key and not track.target.find(marks))
            if now>=track.until or missing:
                lost |= missing
                setattr(self,key,None)
        return lost

    def deadlines(self, now, reduced):
        times=[v.until for v in (self.watch,self.move) if v]
        if not reduced:
            moving = self.move and (self.move.repeat or now<self.move.start+self.move.duration or now>=self.move.until-.30)
            if self.move and now<self.move.until-.30:
                times.append(self.move.until-.30)
            if moving or self.watch and now<self.watch.start+.15:
                times.append(now+1/FPS)
        return times

    def sample(self, home, pose, marks, now, reduced, viewport):
        self.prune(marks,now)
        w,h=viewport
        if not (0<w<math.inf and 0<h<math.inf):raise ValueError('Use a positive display size.')
        position=self.move.position(marks,home,viewport,now,reduced) if self.move else home
        if self.watch:
            watch=self.watch
            target=watch.target.position(marks,now,reduced)
            if target is not None:
                # A common direction for both pupils avoids crossing the eyes
                # near a target. Use actual viewport dimensions for the bearing.
                x,y=(target[0]-position[0])*w/1000,(position[1]-target[1])*h/1000
                if math.hypot(x,y)>=1:
                    angle=math.degrees(math.atan2(y,x))
                    delta=(angle-watch.initial+180)%360-180
                    t=1. if reduced else smooth((now-watch.start)/.14)
                    pose=replace(pose,gaze=round(watch.initial+t*delta)%360,pointing=watch.point and t>=1.)
                else:pose=replace(pose,pointing=False)
        self.viewport=(w,h)
        return position,pose

    def offer(self, action, args, home, pose, marks, now, until, reduced, *, local, repeat=False,
              frame_at=None):
        """Replace one track. Only the renderer can supply a projected handoff frame."""
        self.prune(marks,now)
        prior=self.move if action in ('move','stop_motion') else self.watch
        if prior and prior.local and not local:return False
        if action=='stop_motion':
            self.move=None
        elif action=='release_gaze':
            self.watch=None
        else:
            # Check ownership first. Never retain a pose, a projected target or a callback.
            pos,old=(frame_at(now) if frame_at is not None else
                     self.sample(home,pose,marks,now,reduced,self.viewport))
            if action=='move':
                name,*values,ms=args
                flight=()
                if name=='route':
                    flight=(routes.Flight(*values,duration_ms=ms),)
                    values=[]
                elif name=='swoop':
                    values=list(args[1:3])
                    ms=args[3]
                    flight=args[4:]
                elif name=='hover':
                    flight=tuple(values)
                    values=[]
                duration=ms/1000.
                if duration>until-now:return False
                radius=0
                focus=None
                if name in PATHS:radius=values.pop()
                if values:
                    focus=Target.resolve(values,marks)
                    if not focus:return False
                if name in REACTIONS or name=='hover':until=min(until,now+duration+(0.30 if pos!=home else 0.))
                side=-1 if focus and pos[0]<=focus.position(marks,now,reduced)[0] else 1
                self.move=Move(name,focus,pos,radius,side,now,duration,until,local,repeat and name in PATHS,flight)
            elif action in ('look_at','point_at'):
                target=Target.resolve(args,marks)
                if not target:return False
                self.watch=Watch(target,action=='point_at',now,until,old.gaze,local)
            else:return False
        return True
