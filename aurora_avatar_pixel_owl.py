"""Cinder, an original tiny lantern owl painted on a 56 by 48 logical grid."""
from functools import lru_cache
import math
import re

WIDTH, HEIGHT = 56, 48
PALETTE = {
    "K":"#17182d", "D":"#322441", "V":"#593458", "R":"#a7424c",
    "C":"#d35a39", "O":"#f68839", "G":"#ffc655", "L":"#ffe798",
    "W":"#fff9d9", "B":"#1c445c", "T":"#338998", "A":"#64efd7",
    "P":"#ff8491",
}


@lru_cache(maxsize=96)
def sprite(pose, phase=0):
    """Immutable transparent rows for an expression and a local 8-frame wing cycle."""
    rows = [[" "]*WIDTH for _ in range(HEIGHT)]
    phase %= 8
    bob = (0,-1,-1,0,1,1,0,0)[phase]
    flap = (0,-1,-3,-2,0,2,3,1)[phase]
    def dot(x,y,col):
        x,y=round(x)+27,round(y)+23+bob
        if 0<=x<WIDTH and 0<=y<HEIGHT:
            rows[y][x]=col

    def line(a,b,c,d,col):
        n=max(1,abs(c-a),abs(d-b))
        for i in range(n+1):
            dot(a+(c-a)*i/n,b+(d-b)*i/n,col)

    def oval(x,y,rx,ry,col):
        for dy in range(-ry,ry+1):
            width=int(rx*math.sqrt(max(0.,1-(dy/(ry+.2))**2))+.3)
            line(x-width,y+dy,x+width,y+dy,col)

    def gem(x,y,col):
        line(x-1,y,x+1,y,col)
        line(x,y-1,x,y+1,col)
        dot(x,y,"W")

    def fan(side, lift):
        # Layered flight feathers with warm rim light above cool shadow.
        for n in range(3):
            ox,oy=side*(21-2*n),lift+3+4*n
            for j in range(7):
                line(side*(8+j//3),5+n*3+j//2,ox-side*(j//2),oy+j,("K","G","O","R","V","D","K")[j])
            dot(ox-side,oy+1,"W")

    angle=math.radians(pose.gaze)
    dx,dy=math.cos(angle),-math.sin(angle)
    look_x,look_y=round(1.6*dx),round(1.6*dy)
    for side in (-1,1):
        fan(side,flap+(-7 if pose.face=="cheer" or pose.pointing and dx*side>0 else 0))
    for x,y in ((-18,-13),(21,-7),(-23,13),(18,15)):
        dot(x,y,"O")
    # Tail, round layered breast, two tiny brass feet.
    for side in (-1,1):
        line(side*2,10,side*7,19,"K")
        line(side,10,side*6,19,"V")
        line(side,10,side*5,19,"O")
    oval(0,8,12,10,"K")
    oval(0,8,11,9,"V")
    oval(0,8,9,8,"R")
    oval(0,8,7,8,"O")
    oval(0,8,5,7,"L")
    for side in (-1,1):
        for j in range(3):
            line(side*(4+j),15,side*(5+j),17,"K")
            dot(side*(4+j),16,"G")
        line(side*10,5,side*3,11,"K")
        line(side*10,4,side*3,10,"G")
    oval(0,11,3,4,"D")
    oval(0,11,2,3,"T")
    gem(0,10,"A")
    # Split crest and ear tufts. The swept silhouette stays legible at 1x.
    for side in (-1,1):
        for j in range(10):
            line(side*13,-17+j,side*(4+j),-12+j,"K")
            if 0<j<9:
                line(side*12,-16+j,side*(5+j//2),-11+j,"G" if j==1 else "C" if j<5 else "V")
    oval(0,-3,14,12,"K")
    oval(0,-3,13,11,"C")
    oval(0,-4,12,10,"O")
    oval(0,-6,10,8,"G")
    for side in (-1,1):
        oval(side*6,-2,7,8,"R")
        oval(side*6,-3,7,7,"L")
        oval(side*6,-4,6,6,"W")
        ex,ey=side*6,-3
        oval(ex,ey,5,5,"D")
        oval(ex,ey-1,4,4,"K")
        asleep=pose.face=="sleepy" or (side>0 and pose.face=="wink")
        if pose.face=="love":
            oval(ex-1,ey-1,1,1,"P")
            oval(ex+1,ey-1,1,1,"P")
            for j in range(3):
                line(ex-2+j,ey+j,ex+2-j,ey+j,"P")
            dot(ex-1,ey-2,"W")
        elif asleep or pose.face=="cheer":
            for shift in (-1,1):
                line(ex+3*shift,ey,ex,ey+(1 if asleep else -2),"G" if asleep else "A")
                line(ex+3*shift,ey+1,ex,ey+(2 if asleep else -1),"O" if asleep else "T")
        else:
            xx,yy=(ex-side*3,ey+side) if pose.face=="goofy" else (ex+look_x,ey+look_y)
            radius=3 if pose.face=="surprised" or (pose.face=="curious" and side<0) else 2
            oval(xx,yy,radius,radius,"A")
            oval(xx,yy,1,2,"B")
            dot(xx-1,yy-1,"W")
            dot(xx+1,yy+1,"W")
        if pose.face in ("focused","confused","curious"):
            slant=2 if pose.face=="focused" else side*2
            line(ex-side*4,-8+slant,ex+side*4,-8-slant,"K")
            line(ex-side*4,-9+slant,ex+side*4,-9-slant,"C")
        if pose.face in ("cheer","wink","happy","love"):
            line(side*7,2,side*10,2,"P")
        line(side*10,-11,side*2,-8,"O")
    for i in range(4):
        line(-3+i,-i-10,0,-i-8,"R")
        line(3-i,-i-10,0,-i-8,"R")
    gem(0,-12,"L")
    oval(0,1,2,2,"K")
    line(-2,0,2,0,"G")
    line(-1,1,1,1,"O")
    if pose.face in ("surprised","cheer"):
        oval(0,3,2,2,"K")
        line(-1,4,1,4,"P")
    elif pose.face in ("happy","wink","love","goofy"):
        line(-2,3,0,4,"R")
        line(0,4,2,3,"R")
    elif pose.face=="confused":
        dot(-1,3,"K")
        dot(-2,4,"K")
    gem(-18,-13+(phase//3),"G")
    gem(20,-8-(phase//4),"L")
    if phase in (1,2,3):
        gem(16,14,"O")
    if pose.pointing:
        # Bright direction pip beyond the wingtip, including vertical angles.
        xx,yy=round(24*dx),round(19*dy)
        for delta in (-1,1):
            line(xx,yy,round(xx-4*dx+3*dy*delta),round(yy-4*dy-3*dx*delta),"G")
        dot(xx,yy,"W")
    return tuple("".join(row) for row in rows)


def _release_images(event):
    """Release Tk images on the owning thread, before its interpreter closes."""
    event.widget._cinder_images.clear()


def _owl_image(canvas, pose, phase, size):
    """Keep at most one eight-frame cycle on this canvas, with a pixel cap."""
    import tkinter as tk
    pixels=WIDTH*HEIGHT*size*size
    if pixels>1024*1024:
        return None
    if not hasattr(canvas,"_cinder_images"):
        canvas._cinder_images={}
        canvas.bind("<Destroy>",_release_images,add="+")
    images=canvas._cinder_images
    key=pose,phase%8,size
    if key in images:
        return images[key]
    # Start fully transparent. Fill only contiguous non-empty scanline runs.
    while images and (len(images)>=8 or
            pixels+sum(WIDTH*HEIGHT*k[2]**2 for k in images)>1024*1024):
        images.pop(next(iter(images)))
    raw=tk.PhotoImage(master=canvas,width=WIDTH,height=HEIGHT)
    for y,row in enumerate(sprite(pose,phase)):
        for run in re.finditer(r"[^ ]+",row):
            colors=" ".join(PALETTE[c] for c in run.group())
            raw.put("{"+colors+"}",to=(run.start(),y))
    image=raw if size==1 else raw.zoom(size,size)
    images[key]=image
    return image


def draw_owl(canvas,x,y,scale,pose,phase):
    """Use nearest-neighbor integer pixels, retaining the large-scale vector path."""
    size=max(1,round(2*scale))
    left,top=round(x)-WIDTH*size//2,round(y)-HEIGHT*size//2
    image=_owl_image(canvas,pose,phase,size) if hasattr(canvas,"tk") else None
    if image is not None:
        canvas.create_image(left,top,image=image,anchor="nw",tags=("ink","foreground","cinder"))
        return
    for y,row in enumerate(sprite(pose,phase)):
        a=0
        while a<WIDTH:
            color=row[a]
            b=a+1
            while b<WIDTH and row[b]==color:
                b+=1
            if color!=" ":
                canvas.create_rectangle(left+a*size,top+y*size,left+b*size,top+(y+1)*size,
                                        fill=PALETTE[color],outline="",tags=("ink","foreground","cinder"))
            a=b
