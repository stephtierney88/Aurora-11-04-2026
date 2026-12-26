"""Opt-in, local avatar/overlay experiment; no runtime or model adapter.

Named vector poses need no external files, animation timers or input hooks.
The revision contract is exercised by an explicit simulated pose request only.
"""
from dataclasses import dataclass
import math
import re
import tkinter as tk
from tkinter import ttk

from aurora_panel_layout import FlowBar, bind_label_wrap

POSES=('idle','look_left','look_right','point_left','point_right','surprised','grin','curious','thinking','wink')
KEY_COLOR='#010203'
GREEN='#00c800'


@dataclass
class AvatarPreviewState:
    """Volatile presentation state. User actions revoke older simulated AI intents."""
    visible: bool=False
    pose: str='idle'
    opacity: float=.78
    style: str='ghost'
    skin: str='ed'
    revision: int=0
    dragging: str | None=None
    closed: bool=False

    def _available(self):
        if self.closed:raise ValueError('Avatar preview is closed.')

    def show(self):
        self._available();self.visible=True;self.revision+=1

    def hide(self):
        self._available();self.visible=False;self.dragging=None;self.revision+=1

    def set_pose(self,pose):
        self._available()
        if pose not in POSES:raise ValueError('Choose a built-in idle, look, point or surprised pose.')
        self.pose=pose;self.revision+=1

    def set_opacity(self,value):
        self._available()
        if type(value) not in (int,float) or not math.isfinite(value) or not .45<=value<=1:
            raise ValueError('Opacity must be between 0.45 and 1.0.')
        self.opacity=float(value);self.revision+=1

    def set_style(self,value):
        self._available()
        if value not in ('panel','ghost'):raise ValueError('Choose panel or ghost style.')
        self.style=value;self.revision+=1

    def set_skin(self,value):
        self._available()
        if value not in ('basic','ed'):raise ValueError('Choose basic or ed skin.')
        self.skin=value;self.revision+=1

    def begin_drag(self,surface):
        self._available()
        if surface not in ('avatar','palette') or not self.visible:raise ValueError('Visible preview surface required.')
        self.dragging=surface;self.revision+=1

    def end_drag(self):
        self._available();self.dragging=None;self.revision+=1

    def simulated_pose(self,pose,*,expected_revision):
        """Preview the future ownership boundary; never called by a live model."""
        self._available()
        if type(expected_revision) is not int or expected_revision!=self.revision or self.dragging or not self.visible:
            return dict(applied=False,reason='user_control_or_stale_revision',revision=self.revision)
        self.set_pose(pose)
        return dict(applied=True,pose=self.pose,revision=self.revision,live_model=False)

    def close(self):
        self.visible=False;self.dragging=None;self.closed=True;self.revision+=1


def preview_command(text):
    """Parse local preview controls only; filenames/raw commands are never executed."""
    if not isinstance(text,str) or len(text)>160 or any(ord(c)<32 for c in text):raise ValueError('Use one short preview command.')
    text=text.strip()
    if text in ('hide_pet','hide_ai_avatar'):return ('hide',None)
    match=re.fullmatch(r'avatar_(style|skin)\s+([a-z]+)',text)
    if match:
        allowed=('panel','ghost') if match[1]=='style' else ('basic','ed')
        if match[2] not in allowed:raise ValueError('Unknown preview '+match[1]+'.')
        return (match[1],match[2])
    match=re.fullmatch(r'avatar_(pose|emote)(?:\s+([a-z_]+)|\(([a-z_]+)\))',text)
    if match:
        pose=match[2] or match[3]
        if pose not in POSES:raise ValueError('Only built-in named poses are available in this preview.')
        return ('pose',pose)
    match=re.fullmatch(r'avatar_opacity(?:\s+([0-9.]+)|\(([0-9.]+)\))',text)
    if match:
        value=float(match[1] or match[2])
        if not .45<=value<=1:raise ValueError('Opacity must be between 0.45 and 1.0.')
        return ('opacity',value)
    raise ValueError('Preview only: avatar_pose look_right, avatar_emote grin, avatar_style ghost, avatar_skin ed, avatar_opacity 0.78, hide_pet or hide_ai_avatar.')


class AvatarPreview:
    """Two owned draggable windows; Hide wins and restores through Panel options."""
    def __init__(self,app,*,open_console):
        self.app=app;self.open_console=open_console;self.state=AvatarPreviewState()
        self.avatar=None;self.palette=None;self._drag=None;self.transparent=False;self.alpha_supported=True
        self.ghost_supported=False;self.headers={}
        self.status=tk.StringVar(master=app,value='Local preview only. No AI is connected. Drag either header; Escape or × hides both.')
        self.command=tk.StringVar(master=app);self.pose=tk.StringVar(master=app,value='idle')
        self.opacity=tk.DoubleVar(master=app,value=self.state.opacity)

    def _header(self,window,title,surface):
        bar=tk.Frame(window,bg='#24344a');bar.pack(fill='x')
        grip=tk.Label(bar,text='⋮⋮',bg='#102010',fg=GREEN,padx=4,pady=5);grip.pack(side='left')
        label=tk.Label(bar,text=title,bg='#24344a',fg='white',padx=8,pady=5);label.pack(side='left',fill='x',expand=True)
        close=tk.Canvas(bar,width=28,height=28,bg='#24344a',highlightthickness=0,takefocus=True)
        close.create_oval(3,3,25,25,outline='#afbdcf',fill='#102010');close.create_text(14,14,text='×',fill='white',font=('Segoe UI',14))
        close.pack(side='right',padx=4);close.bind('<Button-1>',lambda _e:self.hide())
        for key in ('<Return>','<space>'):close.bind(key,lambda _e:self.hide())
        for widget in (bar,label,grip):self._bind_drag(widget,window,surface)
        window.bind('<Escape>',lambda _e:self.hide());window.protocol('WM_DELETE_WINDOW',self.hide)
        self.headers[surface]=(bar,label,close)
        return close

    def _bind_drag(self,widget,window,surface):
        widget.bind('<ButtonPress-1>',lambda e:self.begin_drag(e,window,surface))
        widget.bind('<B1-Motion>',self.move_drag);widget.bind('<ButtonRelease-1>',self.end_drag)

    def _build(self):
        try:
            self.avatar=tk.Toplevel(self.app);self.avatar.withdraw();self.avatar.title('Aurora avatar preview');self.avatar.overrideredirect(True)
            self.avatar.configure(bg='#010203');self.avatar_close=self._header(self.avatar,'Aurora avatar','avatar')
            self.face=tk.Canvas(self.avatar,width=176,height=150,bg='#010203',highlightthickness=0,takefocus=True)
            self.face.pack();self._bind_drag(self.face,self.avatar,'avatar')
            try:self.avatar.wm_attributes('-transparentcolor','#010203');self.transparent=True
            except tk.TclError:self.transparent=False;self.face.configure(bg='#101b2d')
            self.palette=tk.Toplevel(self.app);self.palette.withdraw();self.palette.title('Aurora avatar command preview');self.palette.overrideredirect(True)
            self.palette_close=self._header(self.palette,'Avatar controls · drag to move','palette')
            body=self.panel_body=ttk.Frame(self.palette,padding=10);body.pack(fill='both',expand=True)
            label=ttk.Label(body,text='Avatar / translucent console starter',style='Header.TLabel');label.pack(anchor='w')
            label=ttk.Label(body,textvariable=self.status,justify='left');label.pack(fill='x',pady=5);bind_label_wrap(label)
            bar=FlowBar(body);bar.pack(fill='x')
            self.pose_box=bar.add(ttk.Combobox(bar,textvariable=self.pose,values=POSES,state='readonly',width=15))
            self.pose_box.bind('<<ComboboxSelected>>',lambda _e:self.user_pose(self.pose.get()))
            bar.add(ttk.Button(bar,text='Simulate AI look right',command=lambda:self.simulate('look_right')))
            bar.add(ttk.Button(bar,text='Ghost green style',command=lambda:self.set_style('ghost')))
            bar.add(ttk.Button(bar,text='Ed / basic skin',command=lambda:self.set_skin('basic' if self.state.skin=='ed' else 'ed')))
            ttk.Label(body,text='Palette opacity (avatar stays clear)').pack(anchor='w',pady=(6,0))
            self.slider=ttk.Scale(body,from_=.45,to=1,variable=self.opacity,command=self.change_opacity);self.slider.pack(fill='x')
            ttk.Label(body,text='Local preview commands — no chat sends or runtime commands').pack(anchor='w',pady=(6,0))
            self.entry=ttk.Entry(body,textvariable=self.command);self.entry.pack(fill='x');self.entry.bind('<Return>',lambda _e:self.submit())
            bar=FlowBar(body);bar.pack(fill='x',pady=5)
            bar.add(ttk.Button(bar,text='Apply preview command',command=self.submit))
            bar.add(ttk.Button(bar,text='Open Chat console',command=self.open_console))
            bar.add(ttk.Button(bar,text='Hide avatar + palette',command=self.hide))
            tip=ttk.Label(body,text='Try avatar_pose(look_right), avatar_emote surprised or hide_pet. GIF/clip playback and live AI control come later.',justify='left',style='Muted.TLabel')
            tip.pack(fill='x');bind_label_wrap(tip)
            self._build_ghost()
            self.app.update_idletasks()
            self._place(self.avatar,self.app.winfo_x()+24,self.app.winfo_y()+100,176,184)
            self._place(self.palette,self.app.winfo_x()+215,self.app.winfo_y()+100,480,430)
            self._style_windows();self.render()
        except BaseException:
            for window in (self.avatar,self.palette):
                if window is not None and window.winfo_exists():window.destroy()
            self.avatar=self.palette=None;raise

    def _build_ghost(self):
        body=self.ghost_body=tk.Frame(self.palette,bg=KEY_COLOR,padx=8,pady=6)
        label=tk.Label(body,textvariable=self.status,bg=KEY_COLOR,fg=GREEN,justify='left',anchor='w',
            font=('Consolas',11,'bold'),wraplength=450);label.pack(fill='x',pady=(0,5))
        # Keep a narrow solid input strip so blank input remains a reliable hit target.
        self.ghost_entry=tk.Entry(body,textvariable=self.command,bg='#061006',fg='#21ff45',insertbackground='#21ff45',
            font=('Consolas',12,'bold'),relief='flat',highlightthickness=1,highlightbackground=GREEN,highlightcolor='#21ff45')
        self.ghost_entry.pack(fill='x');self.ghost_entry.bind('<Return>',lambda _e:self.submit())
        row=tk.Frame(body,bg=KEY_COLOR);row.pack(fill='x')
        for text,command in (('Apply',self.submit),('← look',lambda:self.user_pose('look_left')),
            ('point →',lambda:self.user_pose('point_right')),('grin',lambda:self.user_pose('grin'))):
            tk.Button(row,text=text,command=command,bg=KEY_COLOR,fg=GREEN,activebackground='#102410',activeforeground='#21ff45',
                relief='flat',borderwidth=0,font=('Consolas',11,'bold')).pack(side='left',padx=(0,8))
        row=tk.Frame(body,bg=KEY_COLOR);row.pack(fill='x')
        for text,command in (('[Controls]',lambda:self.set_style('panel')),('[Chat console]',self.open_console),('[Hide]',self.hide)):
            tk.Button(row,text=text,command=command,bg=KEY_COLOR,fg=GREEN,activebackground='#102410',activeforeground='#21ff45',
                relief='flat',borderwidth=0,font=('Consolas',11,'bold')).pack(side='left',padx=(0,8))

    def _style_windows(self):
        ghost=self.state.style=='ghost'
        try:
            self.palette.attributes('-transparentcolor',KEY_COLOR if ghost else '')
            self.ghost_supported=ghost
        except tk.TclError:self.ghost_supported=False
        self.panel_body.pack_forget();self.ghost_body.pack_forget()
        use_ghost=ghost and self.ghost_supported
        (self.ghost_body if use_ghost else self.panel_body).pack(fill='both',expand=True)
        bar,label,close=self.headers['palette'];background=KEY_COLOR if use_ghost else '#24344a'
        self.palette.configure(bg=background);bar.configure(bg=background);label.configure(bg=background,fg=GREEN if use_ghost else 'white')
        close.configure(bg=background)
        self.palette.geometry(f"480x{210 if use_ghost else 430}")
        self._apply_alpha()

    def set_style(self,value):
        self.state.set_style(value);self._style_windows()
        self.status.set('Ghost: clear background, green text. Enter local commands; drag the header.' if self.ghost_supported else
            'Panel controls. Ghost transparency unavailable here.' if value=='ghost' else 'Panel style. Opacity affects this whole palette.')

    def set_skin(self,value):
        self.state.set_skin(value);self.render()
        self.status.set('Ed-inspired vector skin (redrawn, not an extracted clip).' if value=='ed' else 'Basic smiley skin.')

    @staticmethod
    def _place(window,x,y,width,height):
        x=max(0,min(int(x),max(0,window.winfo_screenwidth()-width)))
        y=max(0,min(int(y),max(0,window.winfo_screenheight()-height)))
        window.geometry(f'{width}x{height}+{x}+{y}')

    def show(self):
        self.state._available()
        if self.avatar is None:self._build()
        self.state.show();self.avatar.deiconify();self.palette.deiconify()
        self.avatar.lift();self.palette.lift();self.render()
        self.status.set('Local preview only. No AI connected. User drag/Hide overrides simulated pose requests.'+
            (' Opaque avatar fallback.' if not self.transparent else '')+(' Palette opacity unsupported here.' if not self.alpha_supported else '')+
            (' Ghost background unavailable; panel fallback.' if self.state.style=='ghost' and not self.ghost_supported else ''))

    def hide(self):
        if self.state.closed:return
        self.state.hide();self._drag=None
        for window in (self.avatar,self.palette):
            if window is not None:window.withdraw()
        self.status.set('Hidden by user. Only Panel options → Avatar preview can show it again.')

    def user_pose(self,pose):
        self.state.set_pose(pose);self.render();self.status.set('User pose: '+pose+'. Older simulated requests are invalidated.')

    def simulate(self,pose,*,expected_revision=None):
        revision=self.state.revision if expected_revision is None else expected_revision
        result=self.state.simulated_pose(pose,expected_revision=revision)
        if result['applied']:self.render()
        self.status.set('Simulated pose applied; no model call.' if result['applied'] else 'Pose refused: user control, hidden preview or stale request.')
        return result

    def _apply_alpha(self):
        if self.palette is not None:
            try:self.palette.attributes('-alpha',1.0 if self.ghost_supported else self.state.opacity);self.alpha_supported=True
            except tk.TclError:self.alpha_supported=False

    def change_opacity(self,value):
        self.state.set_opacity(float(value));self.opacity.set(self.state.opacity);self._apply_alpha()
        self.status.set(('Panel opacity saved; ghost text stays fully visible.' if self.ghost_supported else f'User palette opacity: {self.state.opacity:.0%}.') if self.alpha_supported else 'Palette opacity unsupported on this window system.')

    def submit(self):
        try:
            action,value=preview_command(self.command.get())
            if action=='hide':self.hide()
            elif action=='pose':self.user_pose(value)
            elif action=='style':self.set_style(value)
            elif action=='skin':self.set_skin(value)
            else:self.change_opacity(value)
        except (ValueError,TypeError) as error:self.status.set(str(error))

    def begin_drag(self,event,window,surface):
        self.state.begin_drag(surface)
        self._drag=(window,event.x_root-window.winfo_x(),event.y_root-window.winfo_y())

    def move_drag(self,event):
        if self._drag and self.state.visible:
            window,dx,dy=self._drag
            self._place(window,event.x_root-dx,event.y_root-dy,window.winfo_width(),window.winfo_height())

    def end_drag(self,_event=None):
        if self._drag:self._drag=None;self.state.end_drag()

    def render(self):
        if self.avatar is None:return
        self.pose.set(self.state.pose);self.face.delete('all')
        if self.state.skin=='ed':self.render_ed();return
        self.face.create_oval(24,10,152,138,fill='#f8cc4e',outline='#b97b22',width=3)
        shift=-7 if self.state.pose in ('look_left','point_left') else 7 if self.state.pose in ('look_right','point_right') else 0
        for x in (61,113):
            self.face.create_oval(x-15,43,x+15,80,fill='white',outline='#58441d',width=2)
            self.face.create_oval(x-6+shift,55,x+6+shift,71,fill='#202536',outline='')
        if self.state.pose=='surprised':self.face.create_oval(77,92,99,120,fill='#202536',outline='')
        else:self.face.create_arc(54,70,122,121,start=195,extent=150,style='arc',outline='#5d3f1b',width=4)
        if self.state.pose.startswith('point_'):
            left=self.state.pose=='point_left'
            self.face.create_line(46 if left else 130,108,6 if left else 170,87,
                fill='#f8cc4e',width=9,arrow='last',arrowshape=(12,15,8))

    def render_ed(self):
        """Vector interpretation of the supplied Ed cursor faces, not frame assets."""
        pose=self.state.pose;yellow='#ffe36a';ink='#302916'
        self.face.create_oval(24,10,152,138,fill=yellow,outline=ink,width=2)
        shift=-7 if pose in ('look_left','point_left') else 7 if pose in ('look_right','point_right','curious') else 0
        for n,x in enumerate((60,112)):
            if pose=='grin' or pose=='wink' and n==1:
                self.face.create_arc(x-14,45,x+14,64,start=5,extent=170,style='arc',outline=ink,width=5)
            else:
                y=44 if pose=='thinking' else 54
                self.face.create_oval(x-13+shift,y-9,x+13+shift,y+17,fill=ink,outline='')
                self.face.create_oval(x-4+shift,y-4,x+14+shift,y+14,fill=yellow,outline='')
        for x in (42,48,54,122,128,134):self.face.create_line(x,84,x-3,93,fill='#b74334',width=2)
        if pose=='grin':
            points=[43,87,133,87]
            points.extend(v for x in range(133,42,-3) for v in (x,87+31*math.sqrt(max(0,1-((x-88)/45)**2))))
            self.face.create_polygon(points,fill='#fff0ae',outline=ink,width=3)
            for x in (58,76,94,112):self.face.create_line(x,88,x,87+31*math.sqrt(1-((x-88)/45)**2),fill=ink,width=2)
        elif pose=='surprised':self.face.create_oval(79,99,97,122,fill=ink,outline='')
        elif pose=='thinking':self.face.create_line(76,111,102,107,fill=ink,width=3)
        else:self.face.create_arc(70,85,113,119,start=220,extent=95,style='arc',outline=ink,width=3)
        if pose.startswith('point_'):
            left=pose=='point_left'
            self.face.create_line(42 if left else 134,111,5 if left else 171,91,fill=yellow,width=10,arrow='last',arrowshape=(12,15,8))

    def close(self):
        if self.state.closed:return
        self.state.close();self._drag=None
        for window in (self.avatar,self.palette):
            if window is not None and window.winfo_exists():window.destroy()
        self.avatar=self.palette=None
