"""Real Tk focus/read-only contracts for shared archive and selective-read details."""
import tkinter as tk
from tkinter import ttk
import unittest

from aurora_transcript_detail import ArchiveViewport, TranscriptDetail
from aurora_selective_read_panel import SelectiveReadDetail


class TranscriptKeyboardTests(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk();self.root.attributes('-alpha',0);self.root.geometry('420x380')
        self.addCleanup(self.root.destroy)
        self.viewport=ArchiveViewport(self.root);self.viewport.pack(fill='both',expand=True)
        self.before=ttk.Button(self.viewport.inner,text='Before');self.before.pack()
        self.detail=TranscriptDetail(self.viewport.inner,readable_formatter=lambda value:value['text'])
        self.detail.pack(fill='both',expand=True)
        self.after=ttk.Button(self.viewport.inner,text='After');self.after.pack()
        self.detail.show({'text':'Saved context line\n'*120});self.root.update()

    def key(self,widget,key):
        widget.focus_force();self.root.update();widget.event_generate(key);self.root.update()

    def test_view_picker_tab_enters_readonly_text(self):
        self.key(self.detail.picker,'<Tab>')
        self.assertIs(self.root.focus_get(),self.detail.text)

    def test_tab_and_shift_tab_leave_text_for_expected_controls(self):
        self.key(self.detail.text,'<Tab>');self.assertIs(self.root.focus_get(),self.after)
        self.key(self.detail.text,'<Shift-Tab>');self.assertIs(self.root.focus_get(),self.detail.picker)
        self.key(self.after,'<Shift-Tab>');self.assertIs(self.root.focus_get(),self.detail.text)

    def test_focus_has_visible_outline_without_removing_canvas_navigation(self):
        for widget in (self.viewport.canvas,self.detail.text):
            self.assertGreater(int(widget['highlightthickness']),0)
            self.assertNotEqual(widget['highlightcolor'],widget['highlightbackground'])
        self.assertTrue(self.root.tk.getboolean(self.viewport.canvas['takefocus']))

    def test_page_down_scrolls_without_editing_saved_content(self):
        before=self.detail.text.get('1.0','end');start=self.detail.text.yview()
        self.key(self.detail.text,'<Next>')
        self.assertGreater(self.detail.text.yview()[0],start[0])
        for key in ('<KeyPress-x>','<BackSpace>','<Delete>','<Return>'):
            self.detail.text.event_generate(key)
        self.root.update();self.assertEqual(before,self.detail.text.get('1.0','end'))
        self.assertEqual(str(self.detail.text['state']),'disabled')

    def test_render_keeps_keyboard_entry_in_readable_and_raw_modes(self):
        for mode in ('Readable','Raw JSON'):
            self.detail.mode.set(mode);self.detail.render();self.key(self.detail.picker,'<Tab>')
            self.assertIs(self.root.focus_get(),self.detail.text)
            self.assertEqual(str(self.detail.text['state']),'disabled')

    def test_selective_content_evidence_and_raw_views_keep_focus_entry(self):
        detail=SelectiveReadDetail(self.viewport.inner);detail.pack()
        self.root.update()
        for mode in ('Content','Evidence','Raw JSON'):
            detail.mode.set(mode);detail.render();self.key(detail.picker,'<Tab>')
            self.assertIs(self.root.focus_get(),detail.text)
            self.assertEqual(str(detail.text['state']),'disabled')


if __name__=='__main__':unittest.main()
