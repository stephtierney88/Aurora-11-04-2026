"""One local receipt observer, transferred between leased dock/pop-out views."""
import tkinter as tk
from tkinter import ttk

from aurora_chat_console_panel import ChatConsolePane


class ConsoleViewOwner:
    """Local Tk lifecycle authority; backend catalog/admission authority is unchanged."""
    def __init__(self,parent,host,*,root=None,client=None):
        self.host=host;self.root=root;self.active=None;self.popup=None;self.lease=0
        self._closed=False;self._moving=False;self._recover_after=None;self._saved=None;self._client=client
        self.tab=ttk.Frame(parent);self.placeholder=ttk.Frame(self.tab,padding=12)
        self.message=tk.StringVar(master=self.tab,value='The console is in a separate window. Docking preserves its pending request and draft.')
        ttk.Label(self.placeholder,textvariable=self.message,wraplength=420).pack(fill='x',pady=8)
        ttk.Button(self.placeholder,text='Focus console window',command=self.focus).pack(anchor='w',pady=4)
        ttk.Button(self.placeholder,text='Dock / restore console here',command=self.dock).pack(anchor='w',pady=4)
        self.holder=ttk.Frame(self.tab);self.holder.pack(fill='both',expand=True)
        pane=ChatConsolePane(self.holder,host,root=root,client=client,view_owner=self,view_lease=1)
        self.lease=1;self.active=host.console=pane;self._client=pane.client;pane.pack(fill='both',expand=True);pane.resume_view()

    def current(self,pane,lease):
        return not self._closed and self.active is pane and self.lease==lease

    def focus(self):
        if self._closed:return False
        self.host.tabs.select(self.tab)
        if self.popup is not None and self.popup.winfo_exists():self.popup.deiconify();self.popup.lift()
        return True

    def pop_out(self):
        if self.popup is not None and self.active is not None:return self.focus()
        return self._move('popout')

    def dock(self):
        if self.active is not None and self.active.location=='dock':return self.focus()
        return self._move('dock')

    def _make_window(self):
        window=tk.Toplevel(self.host.winfo_toplevel())
        try:
            window.withdraw();window.title('Aurora Chat console')
            width=min(860,max(480,window.winfo_screenwidth()-80))
            height=min(740,max(440,window.winfo_screenheight()-80))
            window.geometry(f'{width}x{height}');window.minsize(480,440);window.protocol('WM_DELETE_WINDOW',self.dock)
        except BaseException:window.destroy();raise
        return window

    def _move(self,location):
        if self._closed or self._moving:return False
        self._moving=True;old=self.active;old_window=self.popup;window=None;new=None;parent=None;before=()
        try:
            state=old.snapshot_view() if old is not None else self._saved
            if state is None:raise ValueError('No retained console view state.')
            client=old.client if old is not None else self._client
            if location=='popout':window=self._make_window()
            parent=window if window is not None else self.holder
            before=tuple(parent.winfo_children())
            new=ChatConsolePane(parent,self.host,root=self.root,client=client,view_owner=self,view_lease=self.lease+1,location=location)
            new.restore_view(state);new.pack(fill='both',expand=True)
            if window is not None:window.deiconify();window.lift()
            # Construction/restore can fail without retiring the original view.
        except Exception:
            if parent is not None:
                for child in parent.winfo_children():
                    if child not in before:child.destroy()
            if window is not None and window.winfo_exists():window.destroy()
            if old is not None:old.status.set('Window move failed. Original console and pending request kept; nothing resent.')
            self.message.set('View restoration failed. Retained state kept; use Dock / restore to try again. No command is resent.')
            self._moving=False;return False
        self.lease+=1;self.active=self.host.console=new;self.popup=window;self._client=client;self._saved=None
        if self._recover_after is not None:self.tab.after_cancel(self._recover_after);self._recover_after=None
        if old is not None:old.retire_view();old.destroy()
        if location=='popout':
            self.holder.pack_forget();self.placeholder.pack(fill='both',expand=True)
        else:
            self.placeholder.pack_forget();self.holder.pack(fill='both',expand=True)
            self.host.tabs.select(self.tab)
        if old_window is not None and old_window is not window and old_window.winfo_exists():old_window.destroy()
        if location=='dock' and old is not None:self.host.winfo_toplevel().lift()
        self._moving=False;new.resume_view(state)
        return True

    def view_destroying(self,pane):
        """Capture before Python/Tk child destruction; restore a closed view locally."""
        if self._closed or self._moving or self.active is not pane:return
        self._saved=pane.snapshot_view();self._client=pane.client;self.active=None;self.lease+=1
        pane.retire_view();self.placeholder.pack(fill='both',expand=True)
        self.message.set('Console view closed. Restoring its draft and existing receipt observer; no request is resent.')
        def restore():
            self._recover_after=None
            if not self._closed:self.dock()
        self._recover_after=self.tab.after_idle(restore)

    def close(self):
        """Panel shutdown stops local observation, never the controller console."""
        if self._closed:return
        self._closed=True;self.lease+=1
        if self._recover_after is not None:self.tab.after_cancel(self._recover_after);self._recover_after=None
        if self.active is not None:
            self._client=self.active.client;self.active.retire_view()
        if self._client is not None:self._client.pending=None
        if self.popup is not None and self.popup.winfo_exists():self.popup.destroy()
        self.popup=None;self._saved=None
