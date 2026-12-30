"""Offline RGBA compositing. Input pixels can come only from a supplied image or test card."""
from __future__ import annotations

import math

from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageFont

from aurora_avatar_effects import paint_effect, particle_share
from aurora_avatar_ink import _face, _paint_mark
from aurora_avatar_markup import COLORS, COVERS
from aurora_avatar_pixel_owl import draw_owl
from aurora_avatar_cast import ROSTER, draw_cast


def test_card(width, height):
    """Fictional data large enough to check cover edges and blur falloff."""
    if not 1 <= width * height <= 4096 * 2160:
        raise ValueError("Choose a smaller practice surface.")
    image = Image.new("RGBA", (width, height), "#102039")
    d = ImageDraw.Draw(image)
    s = min(width/720, height/400)
    for j in range(15):
        x = int((j+.5)*width/15)
        d.line((x,0,x,height), fill="#172e4b", width=1)
    try:
        title = ImageFont.truetype("segoeuib.ttf", max(11,round(22*s)))
        body = ImageFont.truetype("segoeui.ttf", max(10,round(18*s)))
    except OSError:
        title = body = ImageFont.load_default()
    d.text((.09*width,.10*height), "SAMPLE   /   FICTIONAL DATA", fill="#85d6ff", font=title)
    for i, (name, digits, color) in enumerate((("North", "8712  4306", "#7bf4ce"),
                                               ("South", "4315  2804", "#ffce83"),
                                               ("West", "3704  8312", "#cbb2ff"))):
        y = (.29+.21*i)*height
        d.rounded_rectangle((.09*width,y,.91*width,y+.17*height), radius=round(10*s), fill="#203958")
        d.text((.135*width,y+.038*height), name, font=title, fill=color)
        for k in range(13):
            a = (.372+.019*k)*width
            d.line((a,y+.064*height,a,y+(.115-.034*math.cos(k*1.8+i))*height),
                   fill=color, width=max(1,round(5*s)))
        d.text((.68*width,y+.05*height), digits, font=body, fill="white")
    return image


def blur_patch(image, mark):
    """Crop a feather-free Gaussian treatment of a local source. The source is unchanged."""
    w,h=image.size
    a,b,x,y=mark.points
    left,top=int(min(a,x)*w/1000),int(min(b,y)*h/1000)
    right,bottom=math.ceil(max(a,x)*w/1000),math.ceil(max(b,y)*h/1000)
    if right<=left or bottom<=top:
        return None
    radius=max(.7,mark.width*min(w/720,h/400))
    pad=math.ceil(radius*3)
    x0,y0=max(0,left-pad),max(0,top-pad)
    patch=image.crop((x0,y0,min(w,right+pad),min(h,bottom+pad))).filter(ImageFilter.GaussianBlur(radius))
    return (left,top),patch.crop((left-x0,top-y0,right-x0,bottom-y0))


def _curve(points):
    """Quadratic segments through adjacent midpoints, like the smooth Tk brush."""
    if len(points)<3:
        return points
    result=[points[0]]
    for i in range(1,len(points)-1):
        c=points[i]
        end=points[i+1] if i==len(points)-2 else tuple((a+b)/2 for a,b in zip(c,points[i+1]))
        start=result[-1]
        for j in range(1,7):
            u=j/6
            result.append(tuple((1-u)**2*a+2*(1-u)*u*b+u*u*d for a,b,d in zip(start,c,end)))
    return result


def _paint(color, pattern=None):
    if not color:
        return None
    alpha={"gray12":32,"gray25":64,"gray50":128}.get(pattern,255)
    return (*ImageColor.getrgb(color),alpha)


class Raster:
    """The small drawing vocabulary shared with the click-through layer, without Tk."""
    def __init__(self, image):
        self.image=image
        self.d=ImageDraw.Draw(image)

    def _shape(self, draw, coords, fill="", outline="", width=1, stipple=None, **kw):
        x,y,b,r=coords
        draw((min(x,b),min(y,r),max(x,b),max(y,r)),fill=_paint(fill,stipple),
             outline=_paint(outline),width=max(1,round(width)))

    def create_rectangle(self,*coords,**kw):
        self._shape(self.d.rectangle,coords,**kw)

    def create_oval(self,*coords,**kw):
        self._shape(self.d.ellipse,coords,**kw)

    def create_line(self,*coords,fill,width=1,capstyle=None,smooth=False,stipple=None,
                    arrow=None,arrowshape=None,dash=None,**kw):
        points=list(zip(coords[::2],coords[1::2]))
        color=_paint(fill,stipple)
        weight=max(1,round(width))
        if smooth:
            points=_curve(points)
        if dash and len(points)==2:
            a,b=points
            length=math.dist(a,b)
            if length:
                for t in range(0,int(length)+1,sum(dash)):
                    segment=[tuple(x+(y-x)*min(1,k/length) for x,y in zip(a,b)) for k in (t,t+dash[0])]
                    self.d.line(segment,fill=color,width=weight)
        else:
            self.d.line(points,fill=color,width=weight,joint="curve")
        if capstyle=="round":
            r=weight*.49
            for x,y in (points[0],points[-1]):
                self.d.ellipse((x-r,y-r,x+r,y+r),fill=color)
        if arrow:
            (x0,y0),(x,y)=points[-2:]
            angle=math.atan2(y-y0,x-x0)
            a,b=math.cos(angle),math.sin(angle)
            _,length,span=arrowshape
            self.d.polygon([(x,y),(x-length*a-span*b,y-length*b+span*a),
                            (x-length*a+span*b,y-length*b-span*a)],fill=color)

    def create_polygon(self,*coords,fill,outline="",width=1,smooth=False,stipple=None,**kw):
        points=list(zip(coords[::2],coords[1::2]))
        if smooth:
            points=_curve(points+[points[0]])
        self.d.polygon(points,fill=_paint(fill,stipple),outline=_paint(outline),width=max(1,round(width)))


def render_overlay(board, size=(1280,720), *, background=None):
    """Render at the supplied clock. No file, capture device, network or display access."""
    w,h=size
    if (type(w) is not int or type(h) is not int or min(w,h)<1 or w>4096 or h>4096
            or w*h>4096*2160 or (background is not None and background.size!=size)):
        raise ValueError("Choose matching source and output dimensions up to 4096 × 2160.")
    scale=max(.38,min(w/1280,h/720))
    now=board.clock()
    canvas=Raster(Image.new("RGBA",size))
    marks=board.marks()
    budget=particle_share(marks)
    for m in marks:
        if m.tool in COVERS:
            continue
        if m.effect:
            paint_effect(canvas,m,w,h,scale,now,board.reduced,COLORS.get(m.color,m.color),(),budget=budget)
        else:
            _paint_mark(canvas,m,w,h,scale,board.reduced or int(now*2)%2==0,
                        now=None if board.reduced else now)
    if board.visible:
        (x,y),pose=board.character_frame((w,h))
        if board.character=="Cinder owl":
            phase=0 if board.reduced else int(now*6)%8
            draw_owl(canvas,x*w/1000,y*h/1000,scale,pose,phase)
        elif board.character in ROSTER:
            phase=0 if board.reduced else int(now*6)%8
            draw_cast(canvas,x*w/1000,y*h/1000,scale,board.character,pose,phase)
        else:
            _face(canvas,x*w/1000,y*h/1000,45*scale,board.character,pose)
    if background is not None:
        canvas=Raster(Image.alpha_composite(background.convert("RGBA"),canvas.image))
    for m in marks:
        if m.tool not in COVERS:
            continue
        if m.tool=="blur" and background is not None:
            result=blur_patch(canvas.image,m)
            if result:
                at,patch=result
                canvas.image.paste(patch,at)
        else:
            _paint_mark(canvas,m,w,h,scale,True)
    return canvas.image
