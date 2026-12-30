"""Owned, synthetic Tk card checks. No Aurora runtime/provider/capture/input import."""
import gc
import json
from pathlib import Path
import sys
import tkinter as tk
from tkinter import ttk
import unittest

from aurora_conversation import build_conversation_snapshot
from aurora_conversation_navigator import ConversationNavigator
from aurora_conversation_card_panel import ConversationCardInspector


class CardGUIFixture:
    def __init__(self):
        from tests.test_conversation_cards import CardPreferenceTests
        self.core=CardPreferenceTests('test_real_shared_freeze_publish_and_original_preservation')
        self.core.setUp()
        self.root=tk.Tk();self.root.title('Aurora Card Fixture 257')
        self.root.geometry('980x720+80+80')
        self.root.configure(bg='#0b1320')
        style=ttk.Style(self.root);style.theme_use('clam')
        style.configure('.',background='#0b1320',foreground='#e1e9f5')
        style.configure('TButton',padding=6,background='#18283c')
        style.configure('TCombobox',fieldbackground='#18283c',foreground='#e1e9f5')
        style.configure('Treeview',fieldbackground='#151f30',background='#151f30',foreground='#e1e9f5')
        row=self.core.fixture.rows[0]
        row.update(description='Reviewed the fixture; one reference is missing.',
            summary='Saved Summary: the message and its command evidence are separate. The missing file stays unknown; original text is preserved.',
            preferred_view='description',files=[dict(label='Fixture source notes',roles=['read'],evidence='claimed',
            reference=dict(uri='fixture://notes/readme.txt',revision=None,availability='recorded')),
            dict(label='Missing design reference',roles=['referenced'],evidence='claimed',
            reference=dict(uri='fixture://missing/design.md',revision=None,availability='missing'))])
        top=ttk.Frame(self.root);top.pack(fill='x')
        ttk.Label(top,text='Synthetic conversation · provider / desktop input unavailable').pack(side='left',padx=8)
        ttk.Button(top,text='Card / references…',command=self.open).pack(side='left',padx=5)
        ttk.Button(top,text='Narrow',command=lambda:self.resize('540x600')).pack(side='left')
        ttk.Button(top,text='Normal',command=lambda:self.resize('980x720')).pack(side='left')
        values={key:tk.BooleanVar(self.root,value=value) for key,value in [('system',False),('times',True),('models',True),('edits',True)]}
        self.nav=ConversationNavigator(self.root,preferences={'conversation_mini_collapsed':True},
            mode=tk.StringVar(self.root,value='Retained messages'),on_change=self.refresh,**values)
        self.nav.pack(fill='both',expand=True)
        self.panel=None;self.refresh()
        self.nav.selected_message_id=row['message_id'];self.nav.highlight_selection()
        self.root.after(12*60*1000,self.root.destroy)

    def refresh(self):
        self.nav.render(build_conversation_snapshot({'history_store':self.core.fixture.rows}))

    def resize(self,geometry):
        self.root.geometry(geometry)
        if self.panel is not None and self.panel.winfo_exists():
            self.panel.geometry('440x540' if geometry.startswith('540') else '720x750')

    def open(self):
        if self.panel is not None and self.panel.winfo_exists():self.panel.destroy()
        self.panel=ConversationCardInspector(self.root,self.nav.selected_message(),navigator=self.nav,
            root=self.core.fixture.root,send=self.core.send,
            receipt_reader=lambda root,request,**kw:self.core.receipts[request])
        return self.panel

    def close(self):
        try:self.root.destroy()
        except tk.TclError:pass
        self.core.doCleanups()
        self.panel=None;self.nav=None;self.core=None;self.root=None


class CardGUITests(unittest.TestCase):
    def test_missing_description_warning_and_legacy_or_empty_controls(self):
        row=self.fixture.core.fixture.rows[0];row.pop('description')
        self.fixture.nav.card_view.set('Description');self.fixture.refresh()
        self.panel=self.fixture.open();self.fixture.root.update()
        text=self.panel.text.get('1.0','end')
        self.assertTrue(text.startswith('Description: missing; showing summary preview.'))
        self.assertIn('Saved Summary:',text);self.assertTrue(self.panel.text.tag_ranges('card_notice'))
        self.assertTrue(self.fixture.nav.text.tag_ranges('card_notice'))
        for option,expected in [('Original only','original preview'),('Show unavailable','no substitute selected')]:
            self.panel.missing_view.set(option);self.panel.render();self.fixture.refresh()
            self.assertIn(expected,self.panel.text.get('1.0','end'))
        self.panel.view.set('Summary');self.panel.render()
        self.assertFalse(self.panel.text.tag_ranges('card_notice'))
        self.assertNotIn('description',row);self.assertEqual(row['preferred_view'],'description')

    def setUp(self):
        self.fixture=CardGUIFixture();self.addCleanup(self.close_fixture)
        self.panel=self.fixture.open();self.fixture.root.update()

    def close_fixture(self):
        self.fixture.close()
        self.panel=None;self.fixture=None
        # Tk variables must be finalized on their creating (main) thread before
        # a later test starts background publication workers.
        gc.collect()

    def test_summary_description_original_and_temporary_override(self):
        panel=self.panel
        panel.view.set('Description');panel.render()
        self.assertIn('Reviewed the fixture',panel.text.get('1.0','end'))
        self.assertIn('Summary',[item.get('field') for item in panel.links])
        panel.view.set('Summary');panel.render();panel.use_view()
        self.assertIn('Saved Summary',self.fixture.nav.text.get('1.0','end'))
        self.assertNotIn('Description',[item.get('field') for item in panel.links])
        self.assertEqual(self.fixture.core.fixture.rows[0]['preferred_view'],'description')
        panel.view.set('Original');panel.render();panel.use_view()
        self.assertIn('Original',self.fixture.nav.text.get('1.0','end'))

    def test_reference_selection_and_missing_status(self):
        panel=self.panel;panel.view.set('Summary');panel.render()
        index=next(i for i,item in enumerate(panel.links) if item['label']=='Missing design reference')
        panel.references.selection_set(str(index));panel.inspect_reference()
        self.assertIn('missing',panel.detail.get('1.0','end'))
        self.assertIn('not opened',panel.detail.get('1.0','end'))

    def test_reference_expands_summary_without_publishing(self):
        panel=self.panel;panel.view.set('Description');panel.render()
        panel.references.selection_set('0');panel.expand_reference()
        self.assertEqual(panel.view.get(),'Summary');self.assertEqual(self.fixture.core.sent,[])

    def test_reset_restores_legacy_and_clears_overrides(self):
        self.panel.view.set('Summary');self.panel.use_view()
        self.fixture.nav.reset_view()
        self.assertEqual(self.fixture.nav.card_view.get(),'Original');self.assertEqual(self.fixture.nav.card_overrides,{})

    def test_narrow_geometry_controls_have_scrollable_reach(self):
        self.fixture.resize('540x600');self.fixture.root.update()
        self.assertLessEqual(self.panel.save_button.winfo_width(),self.panel.winfo_width())
        self.assertGreater(self.panel.text.winfo_width(),200)
        self.assertGreater(self.panel.references.winfo_width(),200)
        self.assertTrue(self.panel.save_button.winfo_ismapped())

    def test_stale_gui_save_is_rejected_by_shared_runtime(self):
        self.panel.view.set('Summary');self.panel.render()
        self.fixture.core.fixture.rows[0]['summary']='changed after inspect'
        self.panel.save();self.panel.poll()
        self.assertTrue(self.panel.submission.done)
        self.assertIn('Not confirmed',self.panel.status.get())
        self.assertEqual(len(self.fixture.core.sent),1)

    def test_close_cancels_own_pending_callback(self):
        self.panel.view.set('Summary');self.panel.render();self.panel.save()
        pending=self.panel._poll_after
        self.panel.destroy();self.fixture.root.update()
        self.assertNotIn(str(pending),self.fixture.root.tk.call('after','info'))

    def test_saved_preference_uses_receipts_then_follows_after_refresh(self):
        self.panel.view.set('Summary');self.panel.save();self.panel.poll()
        self.assertTrue(self.panel.submission.done)
        self.assertIn('Preferred view saved',self.panel.status.get())
        self.fixture.nav.card_view.set('Saved preference');self.fixture.refresh()
        self.assertIn('Saved Summary',self.fixture.nav.text.get('1.0','end'))
        self.assertEqual(self.fixture.core.fixture.rows[0]['content']['text'],'Original 🙂 response')

    def test_readonly_text_tab_does_not_trap_keyboard(self):
        self.panel.text.focus_force();self.fixture.root.update()
        self.panel.text.event_generate('<Tab>');self.fixture.root.update()
        self.assertIsNot(self.panel.focus_get(),self.panel.text)


if __name__=='__main__':
    if '--fixture' in sys.argv:
        fixture=CardGUIFixture()
        Path(sys.argv[-1]).write_text(json.dumps({'scratch':str(fixture.core.fixture.root)}))
        try:fixture.root.mainloop()
        finally:fixture.close()
    else:unittest.main()
