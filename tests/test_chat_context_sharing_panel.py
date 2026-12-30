"""Guarded Tk + real catalog. No desktop automation, screen read, model or network."""
import unittest

from tests import test_chat_workspace_panel as fixtures
from aurora_chat_context_sharing_panel import ReferenceCopyWindow


class CopyWindowTests(unittest.TestCase):
    def setUp(self):
        self.b=fixtures.WorkspaceTests()
        self.b.setUp()
        self.addCleanup(self.b.doCleanups)
        self.b.load()
        self.b.choose(self.b.a)
        self.p=self.b.pane
        self.editor=self.p.context_editor
        self.runtime=self.b.base.base
        self.h=self.runtime.catalog.open_history(self.b.a)
        self.source=self.runtime.catalog.open_history(self.b.b)
        self.put(self.source,'PRIVATE SOURCE',[('Roadmap','Keep BLUE.'),('Handoff','n'*2050),
                                            ('Empty draft','Exclude this text.')])

    @staticmethod
    def put(history,instructions,refs,request='seed'):
        return history.save_context(
            dict(instructions=instructions,references=[dict(label=k,text=v) for k,v in refs]),
            expected_version=history.context()['version'],request_id=request)['context']

    def open(self,load=True):
        self.d=self.editor.open_copy()
        self.assertIsInstance(self.d,ReferenceCopyWindow)
        self.d.withdraw()
        self.b.window.update()
        if load:
            self.d.load()
            self.b.drain()
            self.assertIsNotNone(self.d.page,self.p.status.get())
        return self.d

    def pick(self,index):
        self.d.tree.selection_set(str(index))
        self.d.tree.focus(str(index))
        self.b.window.update()

    def preview(self):
        self.d.preview()
        self.b.drain()
        self.assertIsNotNone(self.d.review,self.p.status.get())

    def test_open_and_inspect_are_inert_with_explicit_paging(self):
        calls=len(self.b.client.calls)
        d=self.open(load=False)
        self.assertEqual(len(self.b.client.calls),calls)
        self.assertIs(self.editor.open_copy(),d)
        self.assertIsNone(d.grab_current())
        d.load();self.b.drain()
        self.assertEqual(d.chosen,{})
        self.assertNotIn('PRIVATE',str(d.page))
        self.pick(1)
        d.read_source.invoke();self.b.drain()
        self.assertEqual(len(d.text.get('1.0','end-1c')),2048)
        d.more.invoke();self.b.drain()
        self.assertEqual(d.text.get('1.0','end-1c'),'nn')
        self.assertIn('disabled',d.more.state())
        self.assertEqual(self.h.context()['revision'],0)
        self.assertFalse(self.runtime.calls)

    def test_copy_has_explicit_review_preserves_local_and_composer_drafts(self):
        self.put(self.h,'local instructions',[('Local','local notes')])
        self.editor.load();self.b.drain()
        self.editor.instructions.insert('end',' UNSAVED')
        self.p.composer.editor.insert('1.0','draft question')
        self.b.window.update()
        d=self.open()
        d.save();self.assertIsNone(self.p.pending)
        self.pick(1);d.toggle();self.pick(0);d.toggle()
        self.preview()
        self.assertEqual(d.review['plan']['include'],[1,0])
        self.assertIn('Skip   ·   Empty draft',d.report.get('1.0','end'))
        self.assertNotIn('Exclude this text',d.report.get('1.0','end'))
        self.assertEqual(self.h.context()['revision'],1)
        d.save();d.save();self.b.drain()
        self.assertEqual([a['action'] for a in self.b.client.calls].count('apply_context_copy'),1)
        saved=self.h.context()
        self.assertEqual(saved['revision'],2)
        self.assertEqual(saved['config']['instructions'],'local instructions')
        self.assertEqual([r['label'] for r in saved['config']['references']],['Local','Handoff','Roadmap'])
        self.assertIn('UNSAVED',self.editor.instructions.get('1.0','end'))
        self.assertIsNone(self.editor.view()['base'])
        self.assertEqual(self.editor.view()['copy_receipt']['reference'],saved['reference'])
        self.assertFalse(self.runtime.calls)
        self.assertIsNone(self.p.context)
        self.assertFalse(self.p.composer.use_context.get())
        self.assertEqual(self.p.composer.editor.get('1.0','end-1c'),'draft question')
        self.assertFalse(self.runtime.q.pending()['total'])

    def test_conflict_requires_choice_and_preview_cannot_follow_changed_choices(self):
        self.put(self.h,'local',[('Roadmap','Keep ORANGE.')])
        d=self.open()
        d.read_local.invoke();self.b.drain()
        self.assertEqual(d.text.get('1.0','end-1c'),'Keep ORANGE.')
        d.back();d.toggle();self.preview()
        self.assertIn('disabled',d.save_button.state())
        d.save();self.assertIsNone(self.p.pending)
        d.back();d.replace.invoke()
        self.assertIsNone(d.review)
        self.preview()
        self.assertIn('Replace local text',d.report.get('1.0','end'))
        self.assertNotIn('disabled',d.save_button.state())
        d.back();d.toggle()
        self.assertIsNone(d.review)
        d.save();self.assertIsNone(self.p.pending)
        d.allow_replace();self.preview();d.save();self.b.drain()
        self.assertEqual(self.h.context()['config']['references'][0]['text'],'Keep BLUE.')

    def test_close_during_save_keeps_receipt_only_for_original_chat(self):
        d=self.open()
        d.toggle();self.preview();d.save()
        self.assertIsNotNone(self.p.pending)
        old=self.editor.key
        d.destroy();self.b.choose(self.b.b);self.b.drain()
        self.assertIsNone(self.editor.copy_window)
        self.assertFalse(self.editor.view().get('copy_receipt'))
        self.assertEqual(self.editor.view(old)['copy_receipt']['reference'],self.h.context()['reference'])
        self.assertIsNone(self.editor.view(old).get('copy_attempt'))
        self.assertFalse(self.runtime.calls)

    def test_late_observation_does_not_switch_target_or_reenable_a_retired_review(self):
        d=self.open(load=False)
        d.load();self.b.choose(self.b.b);self.b.drain()
        self.assertTrue(d.retired)
        self.assertIsNone(d.page)
        self.b.choose(self.b.a)
        self.assertIn('disabled',d.load_button.state())
        self.assertIsNot(self.open(load=False),d)
        self.assertTrue(d.closed)

    def test_lost_copy_receipt_is_inspectable_without_resending_after_refresh(self):
        self.editor.load();self.b.drain()
        d=self.open()
        d.toggle();self.preview();d.save()
        # The store committed. Lose the exact return delivery.
        self.b.client.result={'terminal':True,'memory_command_results':[]}
        self.b.drain()
        self.assertEqual(self.h.context()['revision'],1)
        self.assertTrue(self.editor.view().get('copy_attempt'))
        self.p.refresh();self.b.drain();self.b.choose(self.b.a)
        d=self.open(load=False)
        self.assertIn('disabled',d.load_button.state())
        self.assertNotIn('disabled',d.inspect_button.state())
        d.inspect();self.b.drain()
        self.assertFalse(d.attempt())
        self.assertEqual(self.editor.view()['copy_receipt']['reference'],self.h.context()['reference'])
        self.assertEqual(sum(a['action']=='apply_context_copy' for a in self.b.client.calls),1)

    def test_changed_source_requires_fresh_review_and_an_absent_copy_is_not_retried(self):
        d=self.open()
        d.toggle();self.preview()
        self.put(self.source,'changed',[('Only','new')],request='later')
        d.save();self.b.drain()
        self.assertEqual(self.h.context()['revision'],0)
        self.assertIsNone(self.p.owner)
        self.p.refresh();self.b.drain();self.b.choose(self.b.a)
        d=self.open(load=False);d.inspect();self.b.drain()
        self.assertFalse(d.attempt())
        self.assertIn('No copy was recorded',d.status.get())
        self.assertEqual(self.h.context()['revision'],0)

    def test_no_copy_control_for_old_controllers_or_a_managed_target(self):
        previous=self.p.owner['capabilities']
        self.p.owner['capabilities']=[c for c in previous if c!='reviewed_reference_copy']
        self.editor.controls()
        self.assertIn('disabled',self.editor.copy_button.state())
        self.assertIsNone(self.editor.open_copy())
        self.p.owner['capabilities']=previous
        self.p.rows[self.b.a]['managed_reviewer']={'parent_id':self.b.b}
        self.editor.controls()
        self.assertIn('disabled',self.editor.copy_button.state())
        self.assertIsNone(self.editor.open_copy())

    def test_wrong_receipt_cannot_confirm_a_save(self):
        d=self.open()
        d.toggle();self.preview();d.save()
        row=self.b.client.result['memory_command_results'][0]['readback']
        row['receipt']['context_version']='a'*64
        self.b.drain()
        self.assertTrue(self.editor.view()['copy_attempt'])
        self.assertFalse(self.editor.view().get('copy_receipt'))
        self.assertEqual(self.h.context()['revision'],1)

    def test_narrow_mapped_keyboard_access_and_escape(self):
        window=self.b.window
        window.attributes('-alpha',0.0);window.geometry('880x660+25000+25000')
        window.deiconify();self.p.tabs.select(self.editor)
        d=self.open()
        d.attributes('-alpha',0.0);d.geometry('440x530+25000+25000');d.deiconify()
        window.update()
        d.tree.focus_force();window.update()
        d.tree.event_generate('<space>');window.update()
        self.assertEqual(d.chosen,{0:'include'})
        for w in (d.load_button,d.include,d.preview_button,d.read_source,d.close_button):
            self.assertTrue(w.winfo_ismapped(),w['text'])
            self.assertLessEqual(w.winfo_rootx()+w.winfo_width(),d.winfo_rootx()+d.winfo_width(),w['text'])
            self.assertLessEqual(w.winfo_rooty()+w.winfo_height(),d.winfo_rooty()+d.winfo_height(),w['text'])
        self.assertGreaterEqual(d.tree.winfo_height(),50)
        d.tree.event_generate('<Return>');self.b.drain()
        self.assertIn('Keep BLUE.',d.text.get('1.0','end'))
        d.back();self.preview();window.update()
        self.assertTrue(d.save_button.winfo_ismapped())
        self.assertGreaterEqual(d.report.winfo_height(),60)
        d.save_button.focus_force();window.update()
        d.save_button.event_generate('<Escape>');window.update()
        self.assertTrue(d.closed)
        self.assertFalse(self.runtime.calls)
        self.assertEqual(self.h.context()['revision'],0)
