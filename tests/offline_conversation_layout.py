"""Bounded synthetic Tk layout/draft checks; no runtime, provider or injected input."""
import json
from pathlib import Path
import sys
import time
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from aurora_conversation import build_conversation_snapshot, ensure_message_ids
from aurora_conversation_navigator import MessageEditor, ConversationNavigator
from aurora_conversation_delivery import ConversationPopout
from aurora_panel_layout import FocusViewport


def run(inspect=False):
    root = tk.Tk(); root.withdraw()
    errors, checks, samples, windows = [], [], [], []
    root.report_callback_exception = lambda *args: errors.append(str(args))

    def pump(seconds=.12):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            root.update(); time.sleep(.005)
        assert not errors, errors

    def check(name, value):
        assert value, name
        checks.append(name)

    def forbidden(*args, **kwargs):
        raise AssertionError('Layout fixture must not submit commands or messages')

    def reachable(view, control):
        view.reveal(control); pump(.03)
        y = control.winfo_rooty() - view.canvas.winfo_rooty()
        return -20 <= y and y + control.winfo_height() <= view.canvas.winfo_height() + 20

    try:
        draft = 'SYNTHETIC draft · α\nCommands: LITERAL_ONLY()\n' + 'Long message line\n' * 80
        row = {'text': draft, 'model': 'fixture-' + 'long-model-label-' * 18,
               'timestamp_iso': '2026-11-10T15:16:41+00:00', 'message_id': 'a'*32, 'revision': 'b'*64}
        editor = MessageEditor(root, row, root=ROOT, send=forbidden); windows.append(editor)
        editor.text.tag_add('sel', '3.0', '3.4'); editor.pin.set(True)
        for status in ('initial', 'long receipt'):
            if status == 'long receipt':editor.status.set('Synthetic error detail. ' * 60)
            for size in ('420x330', '520x420', '1100x700'):
                editor.geometry(size); pump(.25)
                view = editor.viewport
                check(f'editor {status} {size}: readable draft', editor.text.winfo_ismapped() and editor.text.winfo_height() >= 100)
                check(f'editor {status} {size}: source/draft and pin preserved', editor.text.get('1.0','end-1c') == draft and editor.pin.get())
                check(f'editor {status} {size}: text selection preserved', tuple(map(str, editor.text.tag_ranges('sel'))) == ('3.0','3.4'))
                for control in (editor.text, editor.pin_control, editor.apply_button, editor.close_button):
                    check(f'editor {status} {size}: control reachable {control.winfo_class()}', reachable(view, control))
                before = view.canvas.yview()
                view.reveal(root)
                check(f'editor {status} {size}: foreign focus ignored', view.canvas.yview() == before)
                samples.append(dict(surface='editor',status=status,geometry=editor.geometry(),text_height=editor.text.winfo_height(),content_height=view.inner.winfo_height()))
        view = editor.viewport; editor.destroy(); windows.remove(editor)
        check('editor owned focus/layout bindings removed', view.focus_binding is None and view.layout_binding is None)

        main = tk.Toplevel(root); windows.append(main); main.title('Aurora · synthetic conversation layout')
        page = FocusViewport(main); page.pack(fill='both', expand=True)
        page.inner.columnconfigure(0,weight=1);page.inner.rowconfigure(0,weight=1,minsize=230)
        mode = tk.StringVar(main,value='Current context')
        variables = [tk.BooleanVar(main,value=value) for value in (False,True,True,True)]
        messages = [{'role':'assistant','model':'fixture','content':{'type':'text','text':f'Message {i}\n' + 'Readable synthetic text. '*20}} for i in range(18)]
        ensure_message_ids(messages)
        snapshot = build_conversation_snapshot({'history_store':messages,'recent_prompt_history':messages})
        nav = ConversationNavigator(page.inner,preferences={},mode=mode,system=variables[0],times=variables[1],models=variables[2],edits=variables[3],on_change=lambda:nav.render(snapshot))
        nav.grid(row=0,column=0,sticky='nsew');nav.render(snapshot);nav.selected_message_id=messages[-2]['message_id'];nav.highlight_selection()
        composer=tk.Text(page.inner,height=3,width=20);composer.grid(row=1,column=0,sticky='ew');composer.insert('1.0','Unsent main draft')
        send=ttk.Button(page.inner,text='Send message',command=forbidden);send.grid(row=2,column=0,sticky='w')
        for size in ('520x420','900x650'):
            main.geometry(size);pump(.25)
            for side in ('left','right'):
                nav.dock(side);pump(.1)
                check(f'main {size} {side}: transcript present',nav.text.winfo_ismapped() and nav.text.winfo_height() >= 80)
                check(f'main {size} {side}: composer reachable',reachable(page,composer) and reachable(page,send))
                check(f'main {size} {side}: draft/selection preserved',composer.get('1.0','end-1c')=='Unsent main draft' and nav.selected_message()['message_id']==messages[-2]['message_id'])
        nav.detach();pump(.2)
        for size in ('260x240','330x650'):
            nav.popout.geometry(size);pump(.2)
            for style in ('Readable text','Compact map (legacy)'):
                nav.mini_style.set(style);nav.draw();pump(.06)
                check(f'mini {size} {style}: canvas and hit targets present',nav.canvas.winfo_ismapped() and nav.canvas.winfo_height() >= 32 and len(nav.hit_rows)==len(messages))
                check(f'mini {size} {style}: source/draft untouched',nav.selected_message()['message_id']==messages[-2]['message_id'] and composer.get('1.0','end-1c')=='Unsent main draft')
                samples.append(dict(surface='mini',style=style,geometry=nav.popout.geometry(),canvas_height=nav.canvas.winfo_height(),rows=len(nav.hit_rows)))
        main.tk.call(nav.popout.protocol('WM_DELETE_WINDOW'));pump(.1)
        check('mini close redocks right and keeps selection',nav.popout is None and nav.side=='right' and nav.selected_message()['message_id']==messages[-2]['message_id'])

        # Minimal presentation-only app: every action that could submit work fails.
        main.ui_preferences={};main.conversation_navigator=nav;main.conversation_text=nav.text
        main.conversation_mode_var=mode;main.conversation_status_var=tk.StringVar(main,value='Synthetic source scope. '*25)
        main.conversation_activity_var=tk.StringVar(main,value='Paused; fixture has no runtime.')
        main.conversation_delivery_var=tk.StringVar(main,value='Synthetic delivery detail. '*20)
        main.conversation_outbox=SimpleNamespace(awaiting_rows=lambda:[],revision=0)
        main.open_conversation_outbox=main.toggle_chat_head_request=main.send_raw=main.send_conversation_message=forbidden
        popup=ConversationPopout(main);windows.append(popup);popup.refresh(nav.text.get('1.0','end-1c'))
        popup.composer.insert('1.0','Unsent popout draft')
        for size in ('500x420','820x650'):
            popup.geometry(size);pump(.3)
            popup.page.canvas.yview_moveto(1);pump(.05)
            y=popup.send.winfo_rooty()-popup.page.canvas.winfo_rooty()
            check(f'chat popout {size}: send reachable',0 <= y and y+popup.send.winfo_height() <= popup.page.canvas.winfo_height())
            check(f'chat popout {size}: transcript retained',popup.text.winfo_height()>=100 and 'Message 17' in popup.text.get('1.0','end'))
            check(f'chat popout {size}: independent draft retained',popup.composer.get('1.0','end-1c')=='Unsent popout draft' and composer.get('1.0','end-1c')=='Unsent main draft')
        popup.withdraw();popup.deiconify();pump(.1)
        check('chat hide/reopen preserves unsent draft',popup.composer.get('1.0','end-1c')=='Unsent popout draft')
        if inspect:
            popup.withdraw();main.title('Aurora · narrow transcript337 · synthetic only')
            main.geometry('520x420+50+50');nav.dock('right');pump(.2)
            page.reveal(nav.text);main.protocol('WM_DELETE_WINDOW',root.quit)
            root.after(5*60*1000,root.quit);root.mainloop()
        return dict(status='passed',count=len(checks),checks=checks,samples=samples,callback_errors=errors,native_input_calls=0,provider_calls=0,commands_submitted=0,geometry_only=True)
    finally:
        for window in reversed(windows):
            if window.winfo_exists():window.destroy()
        root.destroy()


if __name__=='__main__':print(json.dumps(run(inspect='--inspect' in sys.argv),indent=2))
