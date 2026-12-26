"""Focus entry must not scroll ancestors instead of the actual focused control."""
from pathlib import Path
import sys
import tkinter as tk
from tkinter import ttk
import unittest
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from aurora_panel_layout import FocusViewport


class FocusViewportTests(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk();self.root.attributes('-alpha',0);self.root.geometry('420x300+20+20')
        self.outside=ttk.Entry(self.root);self.outside.pack(fill='x')
        self.page=FocusViewport(self.root);self.page.pack(fill='both',expand=True)
        self.buttons=[]
        for index in range(25):
            group=ttk.Frame(self.page.inner);group.pack(fill='x',pady=8)
            button=ttk.Button(group,text='Safe fixture control '+str(index));button.pack(fill='x');self.buttons.append(button)
        self.root.update();self.outside.focus_force();self.root.update()

    def tearDown(self):self.root.destroy()

    def show_middle(self):
        target=self.buttons[12]
        y=target.winfo_rooty()-self.page.inner.winfo_rooty()-60
        self.page.canvas.yview_moveto(y/self.page.inner.winfo_height());self.root.update()
        return target

    def test_focus_from_outside_keeps_already_visible_control_stationary(self):
        target=self.show_middle();before=self.page.canvas.yview()
        target.focus_force();self.root.update()
        self.assertEqual(self.root.focus_get(),target)
        self.assertEqual(before,self.page.canvas.yview())

    def test_ancestor_focus_notification_is_not_a_reveal_request(self):
        target=self.show_middle();target.focus_force();self.root.update();self.show_middle()
        before=self.page.canvas.yview()
        self.page._focus_changed(SimpleNamespace(widget=self.page.inner))
        self.assertEqual(before,self.page.canvas.yview())

    def test_keyboard_focus_still_reveals_offscreen_control(self):
        self.page.canvas.yview_moveto(0);self.buttons[-1].focus_force();self.root.update()
        y=self.buttons[-1].winfo_rooty()-self.page.canvas.winfo_rooty()
        self.assertGreaterEqual(y,-2);self.assertLess(y,self.page.canvas.winfo_height())

    def test_focus_outside_does_not_reset_scroll(self):
        self.show_middle();before=self.page.canvas.yview();self.outside.focus_force();self.root.update()
        self.assertEqual(before,self.page.canvas.yview())

    def test_explicit_reveal_is_available_without_focus(self):
        self.page.reveal(self.buttons[-1]);self.root.update()
        self.assertGreater(self.page.canvas.yview()[0],0)
        self.assertEqual(self.root.focus_get(),self.outside)

    def test_reveal_leaves_clearance_around_offscreen_button(self):
        target=self.buttons[12];self.page.canvas.yview_moveto(0)
        self.page.reveal(target);self.root.update()
        top=target.winfo_rooty()-self.page.canvas.winfo_rooty()
        self.assertGreaterEqual(top,0)
        self.assertLessEqual(top+target.winfo_height(),self.page.canvas.winfo_height()-4)

    def test_already_visible_edge_does_not_jump_for_margin(self):
        target=self.buttons[12]
        top=target.winfo_rooty()-self.page.inner.winfo_rooty()
        self.page.canvas.yview_moveto((top-4)/self.page.inner.winfo_height());self.root.update()
        self.assertGreaterEqual(target.winfo_rooty()-self.page.canvas.winfo_rooty(),0)
        before=self.page.canvas.yview();target.focus_force();self.root.update()
        self.assertEqual(before,self.page.canvas.yview())

    def test_pointer_press_on_partially_visible_button_does_not_move_it(self):
        target=self.buttons[12];calls=[];target.configure(command=lambda:calls.append('clicked'))
        top=target.winfo_rooty()-self.page.inner.winfo_rooty()
        self.page.canvas.yview_moveto((top+8)/self.page.inner.winfo_height());self.root.update()
        self.assertLess(target.winfo_rooty()-self.page.canvas.winfo_rooty(),0)
        before=self.page.canvas.yview()
        target.event_generate('<ButtonPress-1>',x=20,y=16);self.root.update()
        self.assertTrue(target.instate(['pressed']))
        self.assertEqual(before,self.page.canvas.yview())
        target.event_generate('<ButtonRelease-1>',x=20,y=16);self.root.update()
        self.assertEqual(calls,['clicked'])

    def test_destroy_detaches_owned_focus_and_layout_bindings(self):
        self.page.destroy();self.root.update()
        self.assertIsNone(self.page.focus_binding)
        self.assertIsNone(self.page.layout_binding)
        self.assertIsNone(self.page._layout_after)


if __name__=='__main__':unittest.main()
