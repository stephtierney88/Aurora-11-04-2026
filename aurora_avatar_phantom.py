"""Prism phantom. Procedural iris filaments and an interlocking grin on a soft black silhouette."""
from functools import lru_cache
import math


@lru_cache(maxsize=1)
def _shadow():
    from PIL import Image,ImageDraw,ImageFilter
    alpha=Image.new('L',(480,384))
    d=ImageDraw.Draw(alpha)
    d.ellipse((31,32,449,350),fill=248)
    d.ellipse((44,79,434,336),fill=255)
    alpha=alpha.filter(ImageFilter.GaussianBlur(16))
    body=Image.new('RGBA',alpha.size,(2,2,6,0))
    body.putalpha(alpha)
    return body


@lru_cache(maxsize=16)
def _iris(side,phase):
    """Fixed color order, changing glints. Each ray has a distinct length."""
    import numpy as np
    from PIL import Image
    y,x=np.mgrid[-85:86,-85:86]
    x,y=(x+.06*y*side)/51,y/58
    a=np.arctan2(y,x)
    r=np.hypot(x,y)
    wave=phase*math.tau/8
    hue=a/math.tau+(.48 if side<0 else .08)+.014*np.sin(4*a+2*r)
    hue=(hue*6)%6
    rgb=np.stack([np.clip(np.abs((hue+k)%6-3)-1,0,1) for k in (0,4,2)],axis=-1)
    fibers=.18*np.cos(31*a+1.9*np.sin(r*9+a)+.3*math.sin(wave))
    fibers+=.13*np.cos(74*a-4*r+.7*np.sin(8*a+wave))+.08*np.cos(157*a+8*r)
    rays=np.clip((.99-r)/.35,0.,1.)*(.90+fibers)
    rim=np.exp(-((r-.84)*28)**2)*.30
    heat=np.exp(-((r-.38)*7.5)**2)*.64
    light=(rays+rim+heat+.18*np.exp(-((r-.85)*3)**2))[...,None]
    image=np.clip(rgb*light*310+np.maximum(0,light-1.04)*230,0,255)
    image*=np.clip(.56+1.2*r,.56,1.)[...,None]
    image+=np.square(np.clip(1-r,0.,1.))[...,None]*14
    alpha=np.clip((1.43-r)*2.6,0.,1.)
    raw=np.dstack((image,255*alpha))
    return Image.fromarray(np.clip(raw,0,255).astype('uint8'))


def _smile(d,face,phase):
    """Large wedge-shaped teeth share the same curved upper and lower edges."""
    depth=81 if face in ('cheer','goofy') else 44 if face in ('focused','neutral','sleepy') else 64
    def vertex(t,lower):
        x=69+345*t
        # Both corners lift, with a slight asymmetric tilt to the whole smile.
        span=4*t*(1-t)
        y=163+22*t+79*span+lower*depth*span**.77
        return round(x),round(y)
    ivory='#fffcf8'
    if face=='surprised':
        d.ellipse((208,229,270,299),fill=ivory)
        d.ellipse((216,235,262,290),fill='#020206')
        return
    arc=[vertex(i/64,0) for i in range(65)]+[vertex(i/64,1) for i in range(64,-1,-1)]
    d.polygon(arc,fill=ivory)
    knots=(.08,.208,.346,.499,.632,.78,.91)
    # Dark triangular seams taper at the roots. A wide facet remains visible
    # at native size, including when the mouth is less open.
    for j,(a,b) in enumerate(zip(knots,knots[1:])):
        mid=(a+b)/2+(.005 if j%2 else -.005)
        lower=vertex(mid,1.)
        for i,v in enumerate((a,b)):
            root=vertex(v,.08 if (i+j)%2 else .045)
            d.polygon([(root[0]-1,root[1]),(root[0]+1,root[1]),
                       (lower[0]+4,lower[1]+1),(lower[0]-4,lower[1]+1)],fill='#020205')
    for u,v in ((.023,.08),(.982,.91)):
        d.line([vertex(u,.97),vertex(v,.1)],width=3,fill='#020205')
    if face in ('happy','wink','love','cheer'):
        glint=vertex(.74,.32)
        if phase in (0,1,2):_spark(d,*glint,9,ivory)


def _spark(d,x,y,r,color):
    d.polygon([(x,y-r),(x+2,y-2),(x+r,y),(x+2,y+2),(x,y+r),(x-2,y+2),(x-r,y),(x-2,y-2)],fill=color)


def phantom_frame(pose,phase):
    """Return a new transparent 480 × 384 frame. Render independently of desktop colors."""
    from PIL import ImageDraw
    base=_shadow().copy()
    d=ImageDraw.Draw(base)
    angle=math.radians(pose.gaze)
    dx,dy=math.cos(angle),-math.sin(angle)
    for side in (-1,1):
        x,y=240+side*85,134+side*15
        if pose.face in ('sleepy','cheer') or (side==1 and pose.face=='wink'):
            sign=1 if pose.face=='sleepy' else -1
            d.line([(x-40,y+10),(x-18,y+sign*14),(x,y+sign*21),
                    (x+15,y+sign*15),(x+40,y+10)],fill='#9afcff',width=9,joint='curve')
            continue
        base.alpha_composite(_iris(side,phase),dest=(x-85,y-85))
        if pose.face=='love':
            for k in (-14,14):d.ellipse((x+k-16,y-21,x+k+16,y+11),fill='#fff1f9')
            d.polygon([(x-30,y-2),(x+30,y-2),(x,y+29)],fill='#fff1f9')
            continue
        sx,sy=(x-18*side,y+6*side) if pose.face=='goofy' else (x+round(dx*12),y+round(dy*11))
        slant=9 if side<0 else -4
        wide=18 if pose.face=='surprised' else 15 if pose.face=='curious' and side==-1 else 11
        points=[]
        for k in (1,-1):
            for j in range(-13,14):
                u=j*k/13
                points.append((sx-u*slant+k*wide*(1-u*u),sy+u*33))
        d.polygon(points,fill='#000002')
        d.ellipse((x-29,y-24,x-19,y-13),fill='#ffffff')
        _spark(d,x-28,y-20,8 if phase in (0,1) else 5,'#fffcf8')
        if pose.face in ('focused','confused','curious'):
            tilt=side*17 if pose.face=='focused' else 16
            d.line([(x-31,y-53+tilt),(x+30,y-53-tilt)],fill='#d6efff',width=6)
    _smile(d,pose.face,phase)
    if pose.pointing:
        x,y=round(240+207*dx),round(190+163*dy)
        d.polygon([(x+19*dx,y+19*dy),(x-9*dx-10*dy,y-9*dy+10*dx),
                   (x-3*dx,y-3*dy),(x-9*dx+10*dy,y-9*dy-10*dx)],fill='#fffad8',outline='#16152e',width=2)
    return base
