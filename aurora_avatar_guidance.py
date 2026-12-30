"""Place a direction cue outside a supplied target in the actual rendering viewport."""
from __future__ import annotations

from dataclasses import dataclass, replace
import math

from aurora_avatar_effects import location
from aurora_avatar_motion import Target, target_ref


def arrow_args(values,integer,color,looks):
    """Normalize one point, rectangle or live mark and optional arrow properties."""
    if not values:
        raise ValueError("Supply a point, rectangle or current mark for the arrow.")
    if values[0] in ("point","rect","mark"):
        mode,*rest=values
    elif len(values) in (2,4):
        mode,rest=("point" if len(values)==2 else "rect"),values
    else:
        raise ValueError("Use point,x,y or rect,x1,y1,x2,y2 or mark,ID.")
    n={"point":2,"rect":4,"mark":1}[mode]
    if not n<=len(rest)<=n+5:
        raise ValueError("Arrow options are direction, gap, length, color and width.")
    coords=(target_ref(rest[0]),) if mode=="mark" else tuple(integer(v) for v in rest[:n])
    if n==4 and (coords[0]==coords[2] or coords[1]==coords[3]):
        raise ValueError("Draw a visible target rectangle.")
    properties=["auto",42 if mode=="point" else 16,114,"Gold",5]
    properties[:len(rest)-n]=rest[n:]
    angle,gap,length,paint,width=properties
    if angle!="auto":
        angle=looks[angle] if type(angle) is str and angle in looks else integer(angle,-360,360)%360
    return (mode,*coords,angle,integer(gap,0,160),integer(length,24,260),color(paint),integer(width,1,16))


@dataclass(frozen=True)
class Aim:
    direction: str | int = "auto"
    gap: int = 16
    length: int = 114
    target: Target | None = None
    padding: float = 0.
    rotation: float = 0.


def follow_arrow(mark,marks,now,reduced):
    """Keep the original binding while following only its current visible geometry."""
    aim=mark.aim
    parent=aim.target.find(marks)
    if parent is None or parent.aim is not None:
        return None
    if parent.effect:
        points=location(parent,now,reduced)
        padding=parent.effect.size
    else:
        points=parent.points
        padding=parent.padding+parent.width/2 if len(points)==4 else max(40,parent.size)
    if points==mark.points and aim.padding==padding and aim.rotation==parent.angle:
        return mark
    return replace(mark,points=points,aim=replace(aim,padding=padding,rotation=parent.angle))


@dataclass(frozen=True)
class Placement:
    pixels: tuple
    direction: int
    shortened: bool

    def normalized(self,w,h):
        return tuple(v*1000/(h if i%2 else w) for i,v in enumerate(self.pixels))


def placement(mark,w,h):
    """Shoot a ray outward from the center. Fit tail, both head corners and outline.

    The support of the protected rectangle along the ray bounds every target
    pixel. Starting past this distance keeps even an oblique arrow outside.
    A fixed heading may shorten but never flips. Omit it if no useful stroke fits.
    """
    if min(w,h)<4:return None
    scale=max(.38,min(w/1280,h/720))
    spec=mark.aim
    points=mark.points
    x,y=points[0]*w/1000,points[1]*h/1000
    u,v=(points[2]*w/1000,points[3]*h/1000) if len(points)==4 else (x,y)
    cx,cy=(x+u)*.5,(y+v)*.5
    hx,hy=abs(u-x)*.5,abs(v-y)*.5
    width=max(1,round(mark.width*scale))
    pad=(width+2)/2+1.5
    lo=max(6.,14*scale)
    desired=spec.length*scale
    fits=[]
    for angle in ((0,180,270,90,315,225,45,135) if spec.direction=="auto" else (spec.direction,)):
        rad=math.radians(angle)
        dx,dy=-math.cos(rad),math.sin(rad)
        local=rad-math.radians(spec.rotation)
        offset=(hx*abs(math.cos(local))+hy*abs(math.sin(local))+
                (spec.gap+spec.padding)*scale+pad)
        # Even zero requested gap needs stroke clearance on both axes at a
        # corner. Move the tip back along the same ray, never across the target.
        for origin,delta,size in ((cx,dx,w),(cy,dy,h)):
            if delta>1e-8 and origin<pad:
                offset=max(offset,(pad+.01-origin)/delta)
            elif delta< -1e-8 and origin>size-1-pad:
                offset=max(offset,(size-1-pad-.01-origin)/delta)
        tx,ty=cx+dx*offset,cy+dy*offset
        if not (pad<=tx<=w-1-pad and pad<=ty<=h-1-pad):continue
        available=desired
        for pos,delta,size in ((tx,dx,w),(ty,dy,h)):
            if abs(delta)>1e-8:
                edge=pad if delta<0 else size-1-pad
                available=min(available,(edge-pos)/delta)
        # End caps can fit when a triangular wing just clips the edge.
        # Head depth follows the same rule as the shared filled-arrow painter.
        for sign in (-1,1):
            for pos,delta,size in ((tx,dx+sign*.57*dy,w),(ty,dy-sign*.57*dx,h)):
                if abs(delta)>1e-8:
                    edge=pad if delta<0 else size-1-pad
                    space=(edge-pos)/delta
                    if space<max(10.,width*4.2):
                        available=min(available,space/.4)
        if available<lo:continue
        result=Placement((tx+dx*available,ty+dy*available,tx,ty),angle,available<desired-.001)
        if not result.shortened:return result
        fits.append((available,result))
    return max(fits,key=lambda pair:pair[0])[1] if fits else None
