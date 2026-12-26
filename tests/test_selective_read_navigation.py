"""Actual Tk navigation checks; no providers, native input or automatic reads."""
import copy
from pathlib import Path
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

from offline_selective_read_panel import fixture
from aurora2_control_panel import AuroraControlPanel
from aurora_selective_read import read_workspace_portion
from aurora_selective_read_panel import build_read_request


class SelectiveReadNavigationTests(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk();self.root.withdraw();AuroraControlPanel._build_styles(self.root)
        self.temp=tempfile.TemporaryDirectory(prefix='aurora-read-navigation-')
        self.addCleanup(self.temp.cleanup);self.addCleanup(self.root.destroy)
        show=tk.Toplevel.deiconify
        self.hidden=patch.object(tk.Toplevel,'deiconify',lambda w:(w.attributes('-alpha',0),show(w))[-1])
        self.hidden.start();self.addCleanup(self.hidden.stop)
        self.owner,self.preview,self.store=fixture(self.root,Path(self.temp.name)/'workspace','workspace')
        self.reader=self.preview.open_read();self.reader.focus_force();self.root.update()

    def save_read(self):
        d=self.reader
        d.request=build_read_request(d.descriptor,0,40,131072,'saved text')
        d.variables['end'].set('40');d.request_signature=d.signature()
        d.finish(read_workspace_portion(self.store,d.descriptor['identity'],expected_version=d.version,start=0,end=40))
        self.assertIsNotNone(d.result)

    def test_navigation_opens_parent_and_focuses_reload_without_loading(self):
        p=self.preview;d=self.reader;p.withdraw();self.root.update()
        before=(p.version,copy.deepcopy(p.rows),p.tree.selection(),d.signature())
        with patch.object(p,'load_choices',side_effect=AssertionError('implicit reload')),patch.object(p,'launch_job',side_effect=AssertionError('implicit read')):
            self.assertTrue(d.show_source_choices());self.root.update()
        self.assertTrue(p.winfo_viewable());self.assertIs(self.root.focus_get(),p.reload_button)
        self.assertEqual(before,(p.version,p.rows,p.tree.selection(),d.signature()))
        self.assertIn('No choices reloaded',p.status.get())

    def test_stale_read_evidence_remains_frozen_after_navigation(self):
        self.save_read();d=self.reader;saved=copy.deepcopy(d.result);version=d.version
        self.store.create('new synthetic metadata','New note');self.owner.reload_metadata();self.preview.load_choices();self.root.update()
        self.assertFalse(d.parent_valid());self.assertIn('Source choices changed',d.notice.get())
        self.assertEqual(str(d.read_button['state']),'disabled')
        d.source_choices_button.invoke();self.root.update()
        self.assertEqual(d.result,saved);self.assertEqual(d.version,version)
        self.assertIsNone(d.job);self.assertEqual(str(d.copy_button['state']),'normal')

    def test_busy_parent_focuses_choices_without_cancel_or_retry(self):
        marker=object();p=self.preview;p.job=marker;p.controls()
        try:
            with patch.object(p,'cancel',side_effect=AssertionError('cancel')):
                self.assertTrue(self.reader.show_source_choices());self.root.update()
            self.assertIs(p.job,marker);self.assertIs(self.root.focus_get(),p.tree)
            self.assertIn('already running',p.status.get())
        finally:p.job=None

    def test_missing_parent_reports_no_fallback(self):
        self.preview.closed=True
        try:
            self.assertFalse(self.reader.show_source_choices())
            self.assertIn('unavailable',self.reader.status.get())
            self.assertIsNone(self.reader.job)
        finally:self.preview.closed=False

    def test_navigation_does_not_change_file_contents(self):
        def files():return {str(p):p.read_bytes() for p in Path(self.temp.name).rglob('*') if p.is_file()}
        before=files();self.reader.show_source_choices();self.root.update();self.assertEqual(files(),before)

    def test_narrow_form_keeps_navigation_reachable_by_focus(self):
        d=self.reader;d.geometry('360x400');self.root.update();d.viewport.canvas.yview_moveto(1);self.root.update()
        d.source_choices_button.focus_force();self.root.update()
        top=d.viewport.canvas.winfo_rooty();bottom=top+d.viewport.canvas.winfo_height()
        self.assertGreaterEqual(d.source_choices_button.winfo_rooty(),top)
        self.assertLessEqual(d.source_choices_button.winfo_rooty()+d.source_choices_button.winfo_height(),bottom+2)

    def test_tab_leaves_readonly_content_without_editing(self):
        self.save_read();d=self.reader;before=d.detail.text.get('1.0','end')
        d.detail.text.focus_force();self.root.update();d.detail.text.event_generate('<Tab>');self.root.update()
        self.assertIsNot(self.root.focus_get(),d.detail.text);self.assertEqual(before,d.detail.text.get('1.0','end'))

    def test_archived_reader_uses_its_own_parent_without_reading(self):
        owner,p,store=fixture(self.root,Path(self.temp.name)/'archive','archive');d=p.open_read();self.root.update()
        try:
            with patch.object(p,'launch_job',side_effect=AssertionError('implicit read')):
                self.assertTrue(d.show_source_choices());self.root.update()
            self.assertIs(self.root.focus_get(),p.reload_button);self.assertIsNone(d.result)
            self.assertIn('Use current browser page',p.status.get())
        finally:p.destroy()


if __name__=='__main__':unittest.main()
