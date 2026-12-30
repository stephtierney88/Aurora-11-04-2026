"""Focused card keyboard/refresh qualification; owned synthetic UI only."""
import gc
import json
from pathlib import Path
import sys
import tkinter as tk
from tkinter import ttk
import unittest

from tests import test_conversation_card_navigation as navigation


class CardAccessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        navigation.CardNavigationGUITests.setUpClass()

    def setUp(self):
        self.case=navigation.CardNavigationGUITests('test_popout_click_opens_exact_original_source_and_main_action')
        self.case.setUp();self.addCleanup(self.cleanup)
        self.fixture,self.popout=self.case.fixture,self.case.popout

    def cleanup(self):
        self.case.doCleanups();self.case=None;self.fixture=None;self.popout=None;gc.collect()

    def test_refresh_keeps_selected_highlight_at_new_line_positions(self):
        f,p=self.fixture,self.popout
        p.select_card_index(p.card_ranges['second'][0])
        f.core.fixture.rows[0]['content']['text']='Changed earlier text\n'*6
        f.refresh();p.refresh(f.nav.text.get('1.0','end-1c'));f.root.update()
        self.assertEqual(p.card_selected['message_id'],'second')
        self.assertEqual(tuple(map(str,p.text.tag_ranges('card_selected'))),tuple(p.text.index(i) for i in p.card_ranges['second']))
        p.inspect_card();self.assertEqual(f.root.conversation_card_window.row['message_id'],'second')
        self.assertEqual(f.core.sent,[])

    def test_narrow_popout_reveals_focused_actions_from_bottom(self):
        p=self.popout
        self.fixture.root.conversation_delivery_var.set('Long receipt feedback\n'*30)
        p.geometry('520x430');self.fixture.root.update()
        p.page.canvas.yview_moveto(1);self.fixture.root.update()
        action=next(w for w in self.widgets(p) if isinstance(w,ttk.Button) and w.cget('text')=='Card / references…')
        self.assertLess(action.winfo_rooty(),p.page.canvas.winfo_rooty())
        action.focus_force();self.fixture.root.update()
        top=action.winfo_rooty()-p.page.canvas.winfo_rooty()
        self.assertGreaterEqual(top,-1)
        self.assertLessEqual(top+action.winfo_height(),p.page.canvas.winfo_height()+1)

    def test_main_keyboard_selection_opens_exact_source(self):
        f=self.fixture
        f.nav.text.bind('<Control-i>',lambda _e:f.root.inspect_conversation_card())
        f.nav.text.focus_force();f.root.update()
        f.nav.text.mark_set('insert',f.nav.line_ranges['third'][0])
        f.nav.text.event_generate('<KeyRelease>',keysym='Down');f.root.update()
        f.nav.text.event_generate('<Control-i>');f.root.update()
        self.assertEqual(f.root.conversation_card_window.row['message_id'],'third')
        self.assertEqual(f.core.sent,[])

    def test_popout_keyboard_and_readonly_tab_do_not_send(self):
        p=self.popout;f=self.fixture
        p.text.focus_force();f.root.update();p.text.mark_set('insert',p.card_ranges['second'][0])
        p.text.event_generate('<KeyRelease>',keysym='Down');f.root.update()
        p.text.event_generate('<Control-i>');f.root.update()
        self.assertEqual(f.root.conversation_card_window.row['message_id'],'second')
        f.root.conversation_card_window.destroy();p.text.focus_force();f.root.update()
        p.text.event_generate('<Tab>');f.root.update()
        self.assertIsNot(p.focus_get(),p.text);self.assertEqual(f.core.sent,[])

    def test_repeated_refresh_has_one_highlight_and_preserves_draft(self):
        f,p=self.fixture,self.popout;p.select_card_index(p.card_ranges['second'][0])
        p.composer.insert('1.0','Unsent local draft')
        for i in range(6):
            f.core.fixture.rows[0]['content']['text']='Earlier '+str(i)
            f.refresh();p.refresh(f.nav.text.get('1.0','end-1c'));f.root.update()
        self.assertEqual(len(p.text.tag_ranges('card_selected')),2)
        self.assertEqual(p.composer.get('1.0','end-1c'),'Unsent local draft')
        self.assertEqual(f.core.sent,[])
        p.withdraw();p.deiconify();f.root.update()
        self.assertEqual(p.composer.get('1.0','end-1c'),'Unsent local draft')

    @staticmethod
    def widgets(parent):
        for child in parent.winfo_children():
            yield child
            yield from CardAccessTests.widgets(child)


def visible_fixture(report_path):
    """Bounded local fixture, with fake receipts and cleanup even on timeout."""
    CardAccessTests.setUpClass();case=CardAccessTests('test_main_keyboard_selection_opens_exact_source');case.setUp()
    f,p=case.fixture,case.popout;events=[]
    f.root.title('Aurora Card Access Fixture 259')
    f.root.geometry('1000x700+40+40');p.geometry('740x650+220+60')
    f.root.show_tab=lambda _name:None
    f.nav.text.bind('<Control-i>',lambda _e:f.root.inspect_conversation_card())
    original=f.root.inspect_conversation_card
    def inspect():
        original();window=getattr(f.root,'conversation_card_window',None)
        if window is not None and window.winfo_exists():events.append(dict(action='inspect',message=window.row['message_id']))
    f.root.inspect_conversation_card=inspect
    strip=ttk.Frame(p.page.inner);strip.grid(row=9,column=0,sticky='ew')
    def size(width,height):
        p.geometry(f'{width}x{height}');events.append(dict(action='resize',width=width,height=height))
    def refresh():
        f.core.fixture.rows[0]['content']['text']='Refreshed earlier message\nMore earlier detail.'
        f.refresh();p.refresh(f.nav.text.get('1.0','end-1c'));events.append(dict(action='refresh'))
    for label,action in [('Fixture narrow',lambda:size(520,430)),('Fixture normal',lambda:size(740,650)),('Fixture refresh',refresh),('Finish fixture',f.root.destroy)]:
        ttk.Button(strip,text=label,command=action).pack(side='left')
    p.lift();p.text.focus_force();f.root.update()
    metadata=dict(scratch=str(f.core.fixture.root),events=events)
    Path(report_path).write_text(json.dumps(metadata,indent=2))
    try:f.root.mainloop()
    finally:
        metadata['commands']=list(f.core.sent)
        metadata['preferred_view']=f.core.fixture.rows[0].get('preferred_view')
        Path(report_path).write_text(json.dumps(metadata,indent=2))
        case.doCleanups()


if __name__=='__main__':
    if '--fixture' in sys.argv:visible_fixture(sys.argv[-1])
    else:unittest.main()
