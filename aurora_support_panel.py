"""In-app donation reminder; no modal, focus change, terminal/model text or payments."""
import os
import tkinter as tk
from tkinter import ttk
import webbrowser

from aurora_panel_layout import FlowBar,bind_label_wrap
from aurora_support import SupportStore,support_details,public_url,defaults


class SupportPanel:
    def __init__(self,app,root,*,store=None):
        self.app=app;self.store=store or SupportStore();self.url='';self.alternatives=[];self.credit='';self.error='';self.banner=None
        self.timer=None;self.pulse_timer=None;self.closed=False;self.checked=False;self.style=None;self.map_binding=None
        self.vars={};self.message=tk.StringVar(master=app)
        try:
            config=support_details(root/'aurora_support.json');self.url=config['url'];self.alternatives=config['alternatives'];self.credit=config['credit'];self.saved=self.store.read()
        except (OSError,ValueError):self.saved=defaults();self.error='Support settings unavailable; automatic reminders are off.'
        self.destroy_binding=app.bind('<Destroy>',self.destroyed,add='+')

    def settings(self,parent):
        title='Support Aurora / donations (optional)'
        section=self.app._new_settings_section(parent,title)
        section.set_expanded((self.app.ui_preferences.get('sections') or {}).get(title,False),remember=False)
        box=section.body
        self.link=ttk.Button(box,text='Support Aurora',command=self.open_link,state='normal' if self.url else 'disabled');self.link.pack(anchor='w',pady=4)
        label=ttk.Label(box,text=self.url or 'No public donation link is configured in this build.',justify='left');label.pack(fill='x');bind_label_wrap(label)
        for url in self.alternatives:
            ttk.Button(box,text='Alternative: '+url,command=lambda value=url:self.open_link(value)).pack(anchor='w',pady=3)
        if self.credit:ttk.Label(box,text='Creator: '+self.credit+' (X)').pack(anchor='w',pady=3)
        for name,label in (('enabled','Show occasional support reminders'),('popups','Allow the brighter banner (rare; never modal)'),('animation','Gentle gold highlight (brief, visible controls only)')):
            var=self.vars[name]=tk.BooleanVar(master=self.app,value=self.saved[name])
            ttk.Checkbutton(box, text=label, variable=var,
                            command=lambda key=name: self.save_preferences(key)).pack(anchor='w', pady=2)
        text=ttk.Label(box,text='Local UI preferences. At most one draw per day and one reminder per week. Not now snoozes for 30 days. Agent jobs are not counted.',justify='left')
        text.pack(fill='x',pady=4);bind_label_wrap(text)
        self.note=ttk.Label(box,textvariable=self.message,justify='left');self.note.pack(fill='x');bind_label_wrap(self.note)
        self.message.set(self.error or 'Optional support; every feature works without donating.')
        self.link.bind('<Map>',lambda _e:self.animate())
        self.link.bind('<Unmap>',lambda _e:self.stop_animation())

    def arm(self):
        if self.closed or self.error or not self.url or os.environ.get('AURORA_SUPPORT_DISABLED')=='1':return
        self.map_binding=self.app.bind('<Map>',self.mapped,add='+');self.mapped()

    def mapped(self,event=None):
        if event is not None and event.widget is not self.app:return
        if not self.closed and not self.checked and self.timer is None:self.timer=self.app.after(1200,self.startup)

    def startup(self):
        self.timer=None
        if self.closed or self.checked or not self.app.winfo_viewable():return
        self.checked=True
        try:
            decision = self.store.startup()
            self._display_preferences(self.store.read())
            self.style = decision['style'] if self.saved['enabled'] else None
            if self.style:self.show_banner(self.style);self.animate()
        except (OSError,ValueError):self.message.set('Reminder skipped: local support preferences are unavailable. No retry this session.')

    def show_banner(self,style):
        if self.closed or self.banner is not None or not self.url:return
        self.banner=ttk.Frame(self.app.layout_shell,padding=6)
        self.banner.pack(fill='x',after=self.app.header_frame,pady=(0,4))
        label=ttk.Label(self.banner,text='Enjoying Aurora? Optional support helps its development.',foreground='#d4ad55' if style=='accent' else '#9faab9',justify='left')
        label.pack(fill='x');bind_label_wrap(label)
        bar=FlowBar(self.banner);bar.pack(fill='x')
        bar.add(ttk.Button(bar,text='Support Aurora',command=self.open_link))
        for url in self.alternatives:
            bar.add(ttk.Button(bar,text='Cash App' if 'cash.app/' in url else 'Other support option',command=lambda value=url:self.open_link(value)))
        bar.add(ttk.Button(bar,text='Not now · 30 days',command=self.snooze))
        bar.add(ttk.Button(bar,text='Never show again',command=self.disable))
        bar.add(ttk.Button(bar,text='× Close',command=self.dismiss))

    def open_link(self,url=None):
        if self.url and not self.closed:
            selected=self.url if url is None else url
            if selected not in [self.url,*self.alternatives]:return
            try:webbrowser.open(public_url(selected),new=2)
            except (OSError,ValueError):self.message.set('Could not open the public support link.')

    def _display_preferences(self, state):
        self.saved = state
        for key, var in self.vars.items():
            var.set(state[key])

    def save_preferences(self, changed=None):
        self.stop_animation()
        # An older panel may still display values changed in another window.
        # Merge only the user's edit under the shared per-user store lock.
        updates = {key: var.get() for key, var in self.vars.items()
                   if key == changed or (changed is None and var.get() != self.saved[key])}
        try:
            state = self.store.preferences(**updates) if updates else self.store.read()
            self._display_preferences(state)
            self.message.set('Support preferences saved locally.')
            if not self.saved['enabled']:self.dismiss()
        except (OSError,ValueError):
            for key,var in self.vars.items():var.set(self.saved[key])
            self.message.set('Preferences were not confirmed saved; existing values retained.')

    def disable(self):
        self.vars['enabled'].set(False)
        self.save_preferences('enabled')

    def snooze(self):
        try:self.store.snooze();self.message.set('Support reminders snoozed for 30 days.')
        except (OSError,ValueError):self.message.set('Snooze was not saved; this banner is dismissed for now.')
        self.dismiss()

    def dismiss(self):
        self.stop_animation()
        if self.banner is not None:self.banner.destroy();self.banner=None

    def animate(self):
        # Match the local Portal motion preference; finite animation, no idle poll.
        motion=getattr(self.app,'portal_motion_var',None)
        if (self.closed or not self.style or not self.saved['animation'] or not self.saved['enabled']
                or (motion is not None and not motion.get()) or not self.link.winfo_ismapped() or self.pulse_timer is not None):return
        self.frame=0;self.tick()

    def tick(self):
        self.pulse_timer=None
        motion=getattr(self.app,'portal_motion_var',None)
        if self.closed or not self.link.winfo_ismapped() or (motion is not None and not motion.get()):return
        colors=('#a99b74','#c4a956','#dfbd62','#c4a956')
        self.message.set('Optional support · thank you for using Aurora.')
        self.note.configure(foreground=colors[self.frame%len(colors)]);self.frame+=1
        if self.frame<12:self.pulse_timer=self.app.after(300,self.tick)

    def stop_animation(self):
        if self.pulse_timer is not None:self.app.after_cancel(self.pulse_timer);self.pulse_timer=None
        if hasattr(self,'note'):self.note.configure(foreground='#a99b74')

    def destroyed(self,event):
        if event.widget is self.app:self.close()

    def close(self):
        if self.closed:return
        self.closed=True
        for timer in (self.timer,self.pulse_timer):
            if timer is not None:
                try:self.app.after_cancel(timer)
                except tk.TclError:pass
        self.timer=self.pulse_timer=None
        for event,token in (('<Map>',self.map_binding),('<Destroy>',self.destroy_binding)):
            if token:
                try:self.app.unbind(event,token)
                except tk.TclError:pass
