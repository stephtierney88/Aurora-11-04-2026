"""Original procedural desktop companions. All art is created on transparent local grids.

The same pose vocabulary and eight-step clock drive the practice stage, Tk pad
and headless rehearsal. The draw path neither reads local pet files nor obtains
display pixels. Pillow is loaded only when a new character is requested.
"""
from __future__ import annotations

from functools import lru_cache
import math

ROSTER = ('Prism phantom','Signal smile','Puppeteer','Sun cat','Comet cat','Star cat')
CATS = ROSTER[3:]
SIZE = (120,96)
NIGHT,INK,DIM = '#11142c','#20213f','#444472'
IVORY,ICE,GOLD,BRASS = '#fff8db','#79f8ef','#ffcb61','#b86039'
BERRY,ROSE = '#b93e68','#ff8c98'
FLOAT = (0,-1,-2,-1,0,1,2,1)
PAWS = (0,2,4,3,0,-2,-4,-3)


def direction(pose):
    theta=math.radians(pose.gaze)
    return math.cos(theta),-math.sin(theta)


class Pixel:
    """Small integer-coordinate brushes, with a single vertical animation offset."""
    def __init__(self,phase):
        from PIL import Image, ImageDraw
        self.im=Image.new('RGBA',SIZE)
        self.pen=ImageDraw.Draw(self.im)
        self.dy=FLOAT[phase]

    def pair(self,x,y):
        return round(x),round(y+self.dy)

    def oval(self,x,y,a,b,c,edge=None,width=1):
        self.pen.ellipse([self.pair(x-a,y-b),self.pair(x+a,y+b)],fill=c,outline=edge,width=width)

    def line(self,points,color,width=1):
        self.pen.line([self.pair(x,y) for x,y in points],fill=color,width=width,joint='curve')

    def poly(self,points,color,edge=None,width=1):
        pts=[self.pair(x,y) for x,y in points]
        self.pen.polygon(pts,fill=color)
        if edge:self.pen.line(pts+[pts[0]],fill=edge,width=width,joint='curve')

    def arc(self,x,y,a,b,start,end,color,width=1):
        self.pen.arc([self.pair(x-a,y-b),self.pair(x+a,y+b)],start,end,fill=color,width=width)

    def star(self,x,y,r,color):
        self.poly([(x,y-r),(x+1,y-1),(x+r,y),(x+1,y+1),(x,y+r),
                   (x-1,y+1),(x-r,y),(x-1,y-1)],color)
        self.pen.point(self.pair(x,y),fill=IVORY)

    def heart(self,x,y,r,color):
        self.oval(x-r,y,r,r,color)
        self.oval(x+r,y,r,r,color)
        self.poly([(x-2*r,y),(x+2*r,y),(x,y+2*r+1)],color)


def glint(p,x,y,phase,color=ICE):
    for i,(a,b) in enumerate(((-35,-10),(36,-16),(-32,19),(30,26))):
        step=(phase+2*i)%8
        if step<6:p.star(x+a,y+b-step*.6,(1,2,3,4,3,2)[step],color)


def closed(face,side):
    return face in ('cheer','sleepy') or (face=='wink' and side==1)


def eyelid(p,x,y,side,face,color):
    k=3 if face=='sleepy' else -3
    p.line([(x-5,y+2),(x-1,y+k),(x+1,y+k),(x+5,y+2)],color,3)


def expression(p,x,y,side,pose,color):
    if pose.face in ('confused','curious','focused'):
        u=3 if pose.face=='focused' else side*(3 if pose.face=='confused' else -2)
        p.line([(x-side*4,y+u),(x+side*4,y-u)],color,2)


def smile(p,x,y,face,color):
    if face=='goofy':
        p.line([(x-5,y-1),(x-1,y+1),(x+5,y-1)],color,2)
        p.oval(x+2,y+2,2,2,ROSE,color)
    elif face=='surprised':
        p.oval(x,y,3,4,BERRY,color,2)
    elif face=='confused':
        p.line([(x-5,y+1),(x-1,y-1),(x+2,y+1),(x+5,y)],color,2)
    elif face=='cheer':
        p.oval(x,y,6,5,BERRY,color,2)
        p.arc(x,y,4,3,15,165,ROSE,2)
    elif face in ('happy','wink','curious','love'):
        for s in (-1,1):p.arc(x+s*3,y-2,3,3,5,175,color,2)
    else:p.line([(x-3,y),(x+3,y)],color,2)


def direction_tip(p,x,y,pose,radius,color=GOLD):
    if not pose.pointing:return
    dx,dy=direction(pose)
    q,r=x+dx*radius,y+dy*min(radius,34)
    points=[(q+6*dx,r+6*dy),(q-3*dx+5*dy,r-3*dy-5*dx),
            (q-1*dx,r-1*dy),(q-3*dx-5*dy,r-3*dy+5*dx)]
    p.poly(points,color,NIGHT,2)
    p.star(q,r,2,IVORY)


def cat(p,pose,phase,name):
    """A shared silhouette with three palettes, individual markings and animated tails."""
    cream=name=='Sun cat'
    comet=name=='Comet cat'
    fur,lit,shade,edge,eye,iris,accent={
        'Sun cat':('#fff2cc','#fffde7','#e6ad6e','#633648','#ffb52c','#ae4524','#f48b38'),
        'Comet cat':('#4f8cfa','#a4e4ff','#3049ae','#192656','#ffdd58','#fe8042','#a1f5ff'),
        'Star cat':('#302b50','#62548b','#201c3b','#0e1129','#ffed75','#e59829','#ffd55f')
    }[name]
    # Tail curls behind the body. Double outline keeps dark fur readable.
    sway=PAWS[phase]
    tail=[(72,75),(83,76),(91,72),(96,65),(96+sway,57),(92+sway,52),(88+sway,53)]
    for color,width in ((edge,12),(shade,9),(fur,6)):p.line(tail,color,width)
    p.oval(*tail[-1],5,5,lit,edge,2)
    p.arc(93+sway,57,6,5,225,350,lit,2)
    p.oval(60,67,20,18,shade,edge,3)
    p.oval(60,69,13,13,lit)
    for s in (-1,1):
        step=round(s*sway*.45)
        p.oval(60+14*s,79+step,8,6,fur,edge,2)
        p.arc(60+14*s,82+step,4,3,190,350,shade,1)
    # Split ears and folded, rim-lit inner fur.
    for s in (-1,1):
        a=60+s*25
        lift=2 if phase in (2,3) and s==1 else 0
        p.poly([(a+s*3,37),(a+s*5,9+lift),(a-s*1,11+lift),(a-s*17,25)],fur,edge,3)
        p.poly([(a+s,31),(a+s*2,15+lift),(a-s*10,25)],ROSE)
        p.line([(a-s*10,23),(a,14+lift),(a+s*3,13+lift)],lit,2)
        p.line([(a-s*3,25),(a-s*1,22),(a,28)],lit,2)
    p.oval(60,43,31,25,shade,edge,3)
    p.oval(60,40,29,21,fur)
    p.arc(60,42,28,22,211,325,lit,2)
    for s in (-1,1):
        a=60+s*26
        p.poly([(a,43),(a+s*7,47),(a+s*3,50),(a+s*8,54),(a-s*6,59)],fur)
        p.line([(a+s*4,45),(a+s*8,47),(a+s*4,50),(a+s*8,54),(a-s*5,60)],edge,2)
        for i in range(2):
            p.line([(a-s*4,49+i*4),(a+s*10,47+i*8)],edge,1)
            p.line([(a-s*6,34+i*5),(a+s*1,32+i*6)],shade,2)
    if cream:p.oval(60,54,14,8,lit)
    elif comet:p.oval(60,55,14,8,'#81bcff')
    dx,dy=direction(pose)
    for s in (-1,1):
        x,y=60+13*s,43
        if pose.face=='love':
            p.heart(x,y-2,4,BERRY if cream else ROSE)
            p.star(x-3,y-3,2,IVORY)
        elif closed(pose.face,s):
            eyelid(p,x,y,s,pose.face,edge if cream else accent)
        else:
            tall=10 if pose.face=='surprised' or pose.face=='curious' and s==-1 else 8
            p.oval(x,y,8,tall+1,edge)
            p.oval(x,y+1,6,tall-1,iris)
            p.oval(x,y+3,6,tall-3,eye)
            ox,oy=(x-3*s,y+s) if pose.face=='goofy' else (x+round(dx*2),y+round(dy*1.8))
            p.oval(ox,oy,3,tall-2,NIGHT)
            p.oval(ox-2,oy-3,2,2,IVORY)
            p.oval(ox+3,oy+3,1,1,IVORY)
            p.line([(x+s*4,y-tall+1),(x+s*9,y-tall-1)],edge,2)
        expression(p,x,31,s,pose,edge if cream else lit)
        if pose.face in ('happy','wink','cheer'):
            for j in range(3):p.line([(x+5*s+3*j-3,53),(x+5*s+3*j-4,55)],ROSE)
    p.poly([(57,49),(63,49),(60,52)],edge if cream else ROSE)
    smile(p,60,55,pose.face,edge if cream else IVORY)
    if cream:
        for i in range(8):
            a=math.pi*i/4
            p.line([(60+6*math.cos(a),27+6*math.sin(a)),(60+8*math.cos(a),27+8*math.sin(a))],accent,2)
        p.oval(60,27,4,4,GOLD,BRASS)
        p.star(60,27,3,IVORY)
    elif comet:
        p.line([(59,27),(69,23),(72,21)],lit,3)
        p.star(58,28,6,IVORY)
        p.oval(68,28,1,1,ICE)
    else:
        points=[(60+math.sin(i*math.pi/5)*(7 if i%2==0 else 3),
                 27-math.cos(i*math.pi/5)*(7 if i%2==0 else 3)) for i in range(10)]
        p.poly(points,accent,BRASS)
        p.star(60,26,2,IVORY)
    # Ribbon, brass bell and forward paws.
    p.line([(42,62),(53,67),(67,67),(78,62)],edge,7)
    p.line([(42,62),(53,66),(67,66),(78,62)],'#e84f59' if cream else '#36c6c3' if comet else '#ad62ca',4)
    p.oval(60,69,5,5,GOLD,edge,2)
    p.line([(59,71),(61,71)],BRASS,2)
    p.star(59,67,2,IVORY)
    for s in (-1,1):
        px,py=60+10*s,73
        if pose.pointing and (s==1 if dx>=0 else s==-1):
            px,py=60+round(32*dx),48+round(29*dy)
            p.line([(60+s*15,67),(px,py)],edge,10)
            p.line([(60+s*15,67),(px,py)],fur,6)
        elif pose.face=='cheer':px,py=60+s*24,59+sway*s
        p.oval(px,py,6,5,lit,edge,2)
        for j in (-1,1):p.line([(px+j*2,py+2),(px+j*2,py+3)],shade,1)
    glint(p,57,43,phase,accent)
    direction_tip(p,60,46,pose,39,accent)

def signal(p,pose,phase):
    """A worn yellow receiver with a cyan antenna and expressive dark display."""
    x,y=60,47
    s=PAWS[phase]
    p.line([(49,24),(41,10),(35+s,10)],NIGHT,6)
    p.line([(49,24),(41,10),(35+s,10)],'#66dbed',2)
    p.oval(35+s,10,5,5,ICE,NIGHT,2)
    p.star(34+s,9,3,IVORY)
    p.arc(65,25,20,15,249,330,'#75ffda',2)
    p.arc(65,24,25,19,257,312,'#48bde5',2)
    p.oval(x,y,33,33,'#bd5b38',NIGHT,3)
    p.oval(x,y-1,30,29,'#ffc644')
    p.oval(x,y-4,29,25,'#ffde62')
    p.arc(x,y-2,29,28,202,284,IVORY,3)
    for side in (-1,1):
        a=x+31*side
        p.oval(a,y,6,13,'#2b6d86',NIGHT,3)
        p.line([(a+side,y-6),(a+side,y+6)],ICE,2)
        for v in (-3,3):p.line([(a-3,y+v),(a+2,y+v)],NIGHT)
    dx,dy=direction(pose)
    for side in (-1,1):
        ex,ey=x+12*side,39
        if pose.face=='love':
            p.heart(ex,ey-2,4,BERRY)
            p.star(ex-3,ey-3,2,IVORY)
        elif closed(pose.face,side):
            eyelid(p,ex,ey,side,pose.face,NIGHT)
        else:
            r=11 if pose.face=='surprised' or pose.face=='curious' and side==-1 else 9
            p.oval(ex,ey,6,r,IVORY,INK,2)
            ox,oy=(ex-3*side,ey+side) if pose.face=='goofy' else (ex+round(2*dx),ey+round(2*dy))
            p.oval(ox,oy,3,r-4,NIGHT)
            p.oval(ox-1,oy-3,1,1,IVORY)
        expression(p,ex,26,side,pose,INK)
        if pose.face in ('happy','wink','cheer'):
            for i in range(3):p.line([(ex+side*6+i*2,50),(ex+side*5+i*2,53)],'#ea734e')
    if pose.face in ('happy','wink','cheer','love'):
        p.poly([(44,54),(50,57),(64,57),(77,52),(73,61),(66,67),(57,68),(48,62)],NIGHT)
        p.poly([(52,58),(65,58),(73,55),(69,59),(64,60),(55,60)],IVORY)
        p.arc(61,70,10,7,211,332,ROSE,3)
    else:smile(p,x,57,pose.face,NIGHT)
    for i in range(3):p.line([(55+i*5,74),(56+i*5,74)],BRASS,2)
    glint(p,x,y,phase,GOLD)
    direction_tip(p,x,y,pose,39,ICE)


def puppeteer(p,pose,phase):
    """Close study of the operated body. The larger caster stays above this frame."""
    dx,dy=direction(pose)
    brass,bronze,shadow='#e5a250','#9b4b2c','#552f35'
    steel,silver,white='#638393','#c6dce0','#fff7db'
    sway=PAWS[phase]
    x,y=60,23
    # A lifted arm and a slightly bent resting arm with visible shoulder bearings.
    arms=[]
    for s in (-1,1):
        shoulder=(x+12*s,41)
        elbow=(x+19*s,52-s*sway*.35)
        wrist=(x+16*s,64+s*sway*.5)
        if pose.pointing and s==(1 if dx>=0 else -1):
            elbow=(x+15*s+11*dx,43+11*dy)
            wrist=(x+17*s+26*dx,43+26*dy)
        elif pose.face in ('cheer','love') or (s==1 and pose.face=='wink'):
            elbow=(x+24*s,39)
            wrist=(x+30*s+sway,26)
        arms.append((shoulder,elbow,wrist))
        wire=(wrist[0]+s*7+sway*.5,4)
        p.line([wire,wrist],'#436482',2)
        p.line([(wire[0]+1,5),(wrist[0]+1,wrist[1])],GOLD)
        p.star(wire[0]+s,6+phase*3,3,IVORY)
    p.line([(60,4),(60,14)],ICE,1)
    # Vertical antenna, balance fins and neck.
    p.oval(x,9,3,4,GOLD,NIGHT,2)
    p.line([(x,29),(x,48)],NIGHT,11)
    p.line([(x,31),(x,45)],brass,6)
    for i in range(3):p.line([(x-3,34+i*3),(x+3,34+i*3)],bronze,1)
    def joint(a,r):
        p.oval(*a,r,r,bronze,NIGHT,2)
        p.oval(a[0],a[1],r-2,r-2,GOLD,shadow,1)
        p.oval(a[0],a[1],1,1,ICE)
    def limb(a,b):
        p.line([a,b],NIGHT,8)
        p.line([a,b],steel,5)
        p.line([(a[0]-1,a[1]),(b[0]-1,b[1])],silver,3)
        p.line([(a[0]-2,a[1]),(b[0]-2,b[1])],white,1)
    for s,(shoulder,elbow,wrist) in zip((-1,1),arms):
        hip=(x+s*6,61)
        knee=(x+s*9,73-s*sway*.5)
        ankle=(x+s*11,84-s*sway*.6)
        limb(hip,knee);limb(knee,ankle)
        joint(knee,4)
        p.oval(ankle[0]+s,ankle[1]+1,6,4,steel,NIGHT,2)
        p.line([(ankle[0]-3,ankle[1]+2),(ankle[0]+3,ankle[1]+2)],ICE,1)
        limb(shoulder,elbow);limb(elbow,wrist)
        joint(shoulder,5);joint(elbow,4)
        p.oval(*wrist,4,5,GOLD,NIGHT,2)
        if pose.pointing and s==(1 if dx>=0 else -1):
            end=(wrist[0]+dx*9,wrist[1]+dy*9)
            p.line([wrist,end],NIGHT,5);p.line([wrist,end],white,2)
            p.star(*end,4,ICE)
        else:
            for j in (-2,0,2):p.line([(wrist[0]+j,wrist[1]+1),(wrist[0]+j,wrist[1]+4)],shadow,1)
    p.poly([(48,40),(60,38),(72,40),(69,51),(65,55),(68,62),(52,62),(55,55),(51,51)],steel,NIGHT,2)
    p.poly([(50,41),(60,39),(69,41),(66,50),(61,54),(53,49)],silver)
    p.line([(51,42),(56,40),(66,40)],white,2)
    p.line([(53,58),(67,58)],bronze,4)
    p.oval(60,58,3,3,GOLD,shadow)
    p.oval(60,46,6,6,INK,bronze,2)
    p.star(60,46,4,ICE)
    # Pearl shell, copper ear pieces, and a black glass LED face.
    p.oval(x,y,19,16,steel,NIGHT,2)
    p.oval(x,y-2,17,13,silver)
    p.arc(x,y-2,16,13,192,321,white,3)
    p.line([(50,10),(53,8),(57,8)],white,1)
    for s in (-1,1):
        p.oval(x+18*s,y+1,4,8,bronze,NIGHT,2)
        p.line([(x+19*s,y-3),(x+19*s,y+4)],brass,2)
        p.oval(x+18*s,y,1,2,ICE)
    p.oval(x,y+2,15,12,shadow,NIGHT,1)
    p.oval(x,y+2,14,11,'#041523',brass,1)
    p.arc(x,y+1,12,9,202,295,'#29586a',2)
    if pose.face in ('cheer','love'):
        p.heart(x,y+1,4,ICE if pose.face=='cheer' else ROSE)
    else:
        for side in (-1,1):
            ex=x+6*side+round(dx*2)
            ey=y+round(dy*2)
            if pose.face=='goofy':p.oval(x+3*side,ey+side,2,3,ICE)
            elif closed(pose.face,side):eyelid(p,ex,ey,side,pose.face,ICE)
            elif pose.face=='surprised':p.oval(ex,ey,4,5,None,ICE,2)
            elif pose.face=='confused':p.star(ex,ey,4,ICE)
            elif pose.face=='focused':p.line([(ex-2,ey-side),(ex+2,ey+side)],ICE,2)
            elif pose.face=='curious':p.oval(ex,ey,2,5 if side==-1 else 2,ICE)
            else:p.oval(ex,ey,2,3,ICE)
        if pose.face in ('happy','wink'):p.line([(x-3,y+5),(x,y+7),(x+3,y+5)],ICE,1)
        if pose.face=='surprised':p.oval(x,y+7,1,2,ICE)


@lru_cache(maxsize=128)
def _pixels(name,pose,phase):
    p=Pixel(phase)
    if name in CATS:cat(p,pose,phase,name)
    elif name=='Prism phantom':
        from aurora_avatar_phantom import phantom_frame
        from PIL import Image
        frame=phantom_frame(pose,phase)
        # Keep transparent registration margins through the complete hover.
        p.im.alpha_composite(frame.resize((110,88),Image.Resampling.LANCZOS),(5,4+FLOAT[phase]))
    elif name=='Signal smile':signal(p,pose,phase)
    elif name=='Puppeteer':puppeteer(p,pose,phase)
    else:raise ValueError('Choose a registered Little Buddy character.')
    return p.im.tobytes()


def sprite(name,pose,phase=0):
    """Return an independent native-resolution RGBA frame. No backing plate."""
    from PIL import Image
    return Image.frombytes('RGBA',SIZE,_pixels(name,pose,phase%8))


def _drop(event):
    event.widget._buddy_images.clear()


def draw_cast(canvas,x,y,scale,character,pose,phase):
    """Small bounded per-canvas cache. Tk and headless renderers share the same pixels."""
    from PIL import Image
    factor=min(8,max(1,round(scale)))
    w,h=SIZE[0]*factor,SIZE[1]*factor
    i,j=round(x)-w//2,round(y)-h//2
    tk_canvas=hasattr(canvas,'tk')
    key=(character,pose,phase%8,factor)
    if tk_canvas:
        if not hasattr(canvas,'_buddy_images'):
            canvas._buddy_images={}
            canvas.bind('<Destroy>',_drop,add='+')
        cache=canvas._buddy_images
        if key in cache:
            canvas.create_image(i,j,image=cache[key],anchor='nw',tags=('ink','foreground','buddy'))
            return
    image=sprite(character,pose,phase)
    if factor>1:image=image.resize((w,h),Image.Resampling.NEAREST)
    if tk_canvas:
        from PIL import ImageTk
        while cache and (len(cache)>=8 or w*h+sum(v.width()*v.height() for v in cache.values())>1024**2):
            cache.pop(next(iter(cache)))
        cache[key]=ImageTk.PhotoImage(image,master=canvas)
        canvas.create_image(i,j,image=cache[key],anchor='nw',tags=('ink','foreground','buddy'))
    else:
        canvas.image.alpha_composite(image,dest=(i,j))
