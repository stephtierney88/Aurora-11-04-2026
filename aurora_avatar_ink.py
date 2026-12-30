"""Shared vector painting for the Tk projection and offline RGBA renderer."""
import math

from aurora_avatar_markup import ARROWS, COLORS, CORNERS, COVERS, LINES, POINTS
from aurora_avatar_effects import frost, rainbow, tint
from aurora_avatar_guidance import placement

OUTLINE = "#0b1120"


def corner_geometry(mark, w, h, scale):
    """One free elbow, or opposed pairs rotated around a padded region."""
    x,y=mark.points[0]*w/1000,mark.points[1]*h/1000
    length=(mark.size or 42)*scale
    if mark.tool=="corner":
        cx,cy=x,y
        anchors=[(x,y,1,1)]
        region=()
    else:
        x1,x2=sorted((x,mark.points[2]*w/1000))
        y1,y2=sorted((y,mark.points[3]*h/1000))
        cx,cy=(x1+x2)/2,(y1+y2)/2
        margin=mark.padding*scale
        x1,x2,y1,y2=max(0,x1-margin),min(w,x2+margin),max(0,y1-margin),min(h,y2+margin)
        length=max(1,min(length,(x2-x1)*.38,(y2-y1)*.38))
        if not mark.size:
            length=max(1,min(length,(x2-x1)*.32,(y2-y1)*.32))
        anchors=[(x1,y1,1,1),(x2,y2,-1,-1)]
        if mark.tool=="corners":
            anchors.extend(((x1,y2,1,-1),(x2,y1,-1,1)))
        region=((x1,y1),(x2,y1),(x2,y2),(x1,y2))
    angle=math.radians(mark.angle)
    co,si=math.cos(angle),math.sin(angle)
    def rotate(a,b):
        return cx+(a-cx)*co+(b-cy)*si, cy-(a-cx)*si+(b-cy)*co
    strokes=tuple((*rotate(a+dx*length,b),*rotate(a,b),*rotate(a,b+dy*length))
                  for a,b,dx,dy in anchors)
    return strokes,tuple(v for point in region for v in rotate(*point))


def _paint_corners(c, m, w, h, scale, now, tags):
    strokes, region=corner_geometry(m,w,h,scale)
    elapsed=0. if now is None else max(0.,now-m.started)
    color=rainbow(elapsed) if m.color=="Rainbow" else COLORS.get(m.color,m.color)
    strength=0.
    if now is not None and m.motion!="still":
        period=2.4 if m.motion=="breathe" else 1.5
        strength=.5-.5*math.cos(math.tau*elapsed/period)
        if m.motion=="flash":
            strength**=4
    width=max(1,round(scale*(m.width+strength*1.6)))
    if m.opacity and region:
        fill=COLORS.get(m.fill,m.fill) if m.fill and m.fill!="Rainbow" else color
        if m.motion!="flash" or now is None or strength>.12:
            c.create_polygon(*region,fill=tint(fill,"#f3fbff",strength*.25),
                             stipple=f"gray{m.opacity}",outline="",tags=tags)
    for points in strokes:
        for paint,weight in ((OUTLINE,width+2),(tint(color,"#f3fbff",strength*.64),width)):
            c.create_line(*points,fill=paint,width=weight,capstyle="round",joinstyle="round",tags=tags)


def _arrow(c, tool, p, width, col, tags):
    """Anchor the tip exactly, even on a short, up-left or curved stroke."""
    x,y,u,v=p
    distance=math.hypot(u-x,v-y)
    if distance<.01:
        return
    curved=tool=="arc_arrow"
    cx,cy=(x+u)/2+.36*(v-y),(y+v)/2-.36*(u-x)
    tip=min(distance*.4,max(10,width*4.2))
    options=dict(tags=tags,capstyle="round",joinstyle="round")
    for color,weight in ((OUTLINE,width+2),(col,width)):
        if curved:
            c.create_line(x,y,cx,cy,u,v,smooth=True,fill=color,width=weight,**options)
        else:
            shift=tip*.76/distance if tool=="filled_arrow" else 0
            c.create_line(x,y,u-(u-x)*shift,v-(v-y)*shift,fill=color,width=weight,
                          dash=(8,6) if tool=="dash_arrow" else None,**options)
        ends=[(u,v,cx if curved else x,cy if curved else y)]
        if tool=="double_arrow":
            ends.append((x,y,u,v))
        for a,b,tail_x,tail_y in ends:
            angle=math.atan2(b-tail_y,a-tail_x)
            dx,dy=math.cos(angle)*tip,math.sin(angle)*tip
            head=(a-dx-dy*.57,b-dy+dx*.57,a,b,a-dx+dy*.57,b-dy-dx*.57)
            if tool=="filled_arrow":
                if color==col:
                    c.create_polygon(*head,fill=col,outline=OUTLINE,width=1,tags=tags)
            else:
                c.create_line(*head,fill=color,width=weight,**options)


def heart_path(p):
    """A closed two-lobed cubic outline, expressed inside either drag direction."""
    x,y,u,v=p
    left,top=min(x,u),min(y,v)
    w,h=abs(u-x),abs(v-y)
    knots=((.5,.21),(.32,-.16),(0,.02),(0,.31),
           (0,.56),(.29,.79),(.5,1),(.71,.79),(1,.56),(1,.31),
           (1,.02),(.68,-.16),(.5,.21))
    points=[]
    for i in range(0,12,3):
        for j in range(18):
            t=j/18
            weights=((1-t)**3,3*t*(1-t)**2,3*t*t*(1-t),t**3)
            a,b=(sum(q*wgt for q,wgt in zip(axis,weights)) for axis in zip(*knots[i:i+4]))
            points.extend((left+w*a,top+h*b))
    return (*points,*points[:2])


def _heart(c, m, p, col, width, now, kw):
    points=heart_path(p)
    progress=1. if now is None or m.motion!="draw" else max(0.,min(1.,(now-m.started)/.65))
    if m.opacity and (progress>=1. or not m.outline):
        c.create_polygon(*points,fill=COLORS.get(m.fill,m.fill) or col,
                         stipple=f"gray{m.opacity}",outline="",**kw)
    if m.outline:
        segment=points[:max(4,2*(1+round(progress*72)))]
        for paint,weight in ((OUTLINE,width+2),(col,width)):
            c.create_line(*segment,fill=paint,width=weight,joinstyle="round",capstyle="round",**kw)


def _paint_mark(c, m, w, h, scale, blink, *, tags=("ink",), now=None):
    col = COLORS.get(m.color,m.color)
    p = tuple(v*(w if i%2==0 else h)/1000 for i,v in enumerate(m.points))
    x,y = p[:2]
    width = max(1,round(scale*m.width))
    tool = m.tool
    kw = dict(tags=tags)
    if m.aim:
        layout=placement(m,w,h)
        if layout:
            _arrow(c,"filled_arrow",layout.pixels,width,col,tags)
        return
    if tool=="heart":
        _heart(c,m,p,col,width,now,kw)
        return
    if tool in CORNERS:
        _paint_corners(c,m,w,h,scale,now,tags)
        return
    if tool in ARROWS:
        _arrow(c,tool,p,width,col,tags)
        return
    if tool in ("frost","blur"):
        frost(c,p,col,m.width,tags)
        return
    if tool in COVERS:
        color = "#000000" if tool=="blackout" else "#ffffff"
        c.create_rectangle(*p,fill=color,outline=color,**kw)
        return
    if tool in ("highlight","ellipse","box") and (tool!="box" or m.opacity):
        shape=c.create_oval if tool=="ellipse" else c.create_rectangle
        fill=COLORS.get(m.fill,m.fill) if m.fill else col
        shape(*p,fill=fill if m.opacity else "",stipple=f"gray{m.opacity}" if m.opacity else None,
              width=width,outline=col if m.outline else "",**kw)
        return
    def stroke(*coords, **options):
        for paint,weight in ((OUTLINE,width+2),(col,width)):
            c.create_line(*coords,fill=paint,width=weight,capstyle="round",joinstyle="round",**kw,**options)
    if tool in POINTS:
        r = max(6,round((32 if tool=="reticle" else 52 if tool=="spotlight" else 11)*scale))
        if tool=="pin":
            c.create_polygon(x,y,x-r*.85,y-r*1.7,x+r*.85,y-r*1.7,
                             fill=col,outline=OUTLINE,width=2,**kw)
            c.create_oval(x-r,y-r*3,x+r,y-r,outline=OUTLINE,fill=col,width=2,**kw)
            c.create_oval(x-r*.43,y-2.43*r,x+r*.43,y-1.57*r,fill=OUTLINE,outline="",**kw)
        else:
            for paint,weight in ((OUTLINE,width+2),(col,width)):
                c.create_oval(x-r,y-r,x+r,y+r,outline=paint,width=weight,**kw)
            if tool=="reticle":
                for a,b in ((1,0),(-1,0),(0,1),(0,-1)):
                    stroke(x+a*r*.55,y+b*r*.55,x+a*r*1.25,y+b*r*1.25)
                c.create_oval(x-2,y-2,x+2,y+2,outline=OUTLINE,fill=col,**kw)
            else:
                c.create_oval(x-r-5,y-r-5,x+r+5,y+r+5,outline=col,width=1,dash=(4,4),**kw)
    elif tool=="pen":
        stroke(*p,smooth=True,splinesteps=4)
    elif tool in LINES:
        if tool=="highlighter":
            c.create_line(*p,fill=col,width=max(5,round(m.width*4*scale)),
                          stipple="gray50",capstyle="round",**kw)
        elif tool=="underline":
            stroke(x,p[3],p[2],p[3])
        elif tool=="arrow":
            tip=max(7,width*3)
            stroke(*p,arrow="last",arrowshape=(tip,1.45*tip,.6*tip))
        elif tool!="blink_line" or blink:
            stroke(*p)
        else:
            c.create_line(*p,width=width,fill=col,dash=(3,8),**kw)
    else:
        x1,x2=sorted((x,p[2]))
        y1,y2=sorted((y,p[3]))
        if tool=="box":
            stroke(x1,y1,x2,y1,x2,y2,x1,y2,x1,y1)


def _face(c, x, y, r, character, pose):
    """Draw a local expression. Angles increase counterclockwise from right."""
    angle=math.radians(pose.gaze)
    dx,dy=math.cos(angle),-math.sin(angle)
    face=pose.face
    cat=character=="Pixel cat"
    accent="#ffa66f" if cat else "#87e1ff"
    def pts(*coords):
        return tuple((x if i%2==0 else y)+r*v for i,v in enumerate(coords))
    def oval(cx,cy,rx,ry,paint,border="",width=.05):
        c.create_oval(*pts(cx-rx,cy-ry,cx+rx,cy+ry),fill=paint,outline=border,
                      width=max(1,width*r),tags=("ink","foreground"))
    def line(*coords,paint="#f4fbff",width=.065):
        c.create_line(*pts(*coords),smooth=True,fill=paint,capstyle="round",width=max(1,width*r),tags=("ink","foreground"))
    if pose.pointing:
        for color,width in ((OUTLINE,.27),(accent,.14)):
            line(.7*dx,.7*dy,1.2*dx-.12*dy,1.2*dy+.12*dx,1.86*dx,1.86*dy,paint=color,width=width)
            line(1.71*dx,1.71*dy,2.25*dx,2.25*dy,paint=color,width=width)
        oval(1.77*dx,1.77*dy,.19,.19,"#f4fbff",OUTLINE)
    if cat:
        for side in (-1,1):
            c.create_polygon(*pts(side*.94,-.25,side*.87,-1.24,side*.20,-.71),
                             fill=accent,outline=OUTLINE,width=max(1,.07*r),tags=("ink","foreground"))
            c.create_polygon(*pts(side*.78,-.55,side*.77,-1.01,side*.48,-.69),
                             fill="#fb6093",outline="",tags=("ink","foreground"))
    else:
        line(0,-.8,0,-1.27,paint=OUTLINE,width=.11)
        oval(0,-1.26,.115,.115,"#ffda73",OUTLINE)
    oval(0,0,1.,.94,accent,OUTLINE,.075)
    oval(0,0,.85,.76,"#16213d")
    for side in (-1,1):
        ex,ey=side*.32+.15*dx,-.12+.15*dy
        if face=="love":
            c.create_polygon(*heart_path(pts(side*.34-.22,-.34,side*.34+.22,.08)),
                             fill="#ff8fa8",outline="",tags=("ink","foreground"))
        elif face in ("cheer","sleepy") or (side==1 and face=="wink"):
            bend=-.22 if face!="sleepy" else .09
            line(ex-.14,ey,ex,ey+bend,ex+.14,ey)
        else:
            size=.21 if face=="surprised" or (face=="curious" and side<0) else .105 if face=="focused" else .155
            if face=="goofy":ex,ey=side*.16,-.12+side*.09
            oval(ex,ey,.10,size,"#ecfdff")
        if face in ("confused","curious","focused"):
            lift=-.08 if face=="focused" else .12*side
            line(side*.17,-.39-lift,side*.46,-.47+lift,paint=accent,width=.05)
        if face in ("happy","cheer","wink"):
            line(side*.5,.17,side*.38,.17,paint="#ff8fa8",width=.055)
        if cat:
            for yy in (.06,.23):
                line(side*.73,yy,side*1.16,yy+.05,paint=OUTLINE,width=.046)
    if face=="surprised":
        oval(0,.31,.13,.16,"#ff90af")
    elif face in ("happy","wink","cheer","love","goofy"):
        line(-.27,.24,0,.67 if face=="cheer" else .54,.27,.24)
    elif face=="confused":
        line(-.2,.38,0,.22,.2,.34)
    else:
        line(-.15,.32,.18,.24 if face=="curious" else .32)
