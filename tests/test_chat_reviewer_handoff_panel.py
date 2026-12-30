"""Review window and shared parent context. No native input or real transport."""
from copy import deepcopy
import unittest

from tests import test_chat_reviewer_panel as panels, test_chat_reader_runtime as reader


class HandoffPanelTests(unittest.TestCase):
    def setUp(self):
        self.case=panels.ReviewerPanelTests()
        self.case.setUp();self.addCleanup(self.case.doCleanups)
        self.text='Before. Keep BLUE. After.'
        self.calls=[]
        def response(packet,token):
            token.check()
            self.calls.append(packet)
            return reader.response(reader.final(self.text)),packet['auth']['mode'],'fixture'
        self.case.rt.perform_model_http_request=response
        self.c=self.case.host.context_editor

    def answer(self):
        d=self.case.open()
        self.case.create()
        d.run_button.invoke();self.case.drain()
        d.read_button.invoke();self.case.drain()
        self.assertEqual(d.output.get('1.0','end-1c'),self.text[:2048])
        self.assertIsNotNone(d.handoff)
        return d

    def preview(self,d):
        d.output.tag_add('sel','1.8','1.18')
        d.handoff.preview_button.invoke();self.case.drain()
        self.assertTrue(d.handoff.preview,d.status.get())
        self.assertEqual(d.handoff.text,'Keep BLUE.')
        self.assertNotIn('After.',d.output.get('1.0','end-1c'))
        self.assertEqual(d.handoff.preview['handoff']['length'],10)

    def test_selected_answer_saves_once_keeps_both_drafts_and_prior_material(self):
        self.case.save('Local instruction')
        self.c.load();self.case.base.drain()
        self.c.instructions.insert('end',' UNSAVED')
        self.case.host.composer.editor.insert('1.0','DRAFT')
        self.case.base.window.update()
        d=self.answer()
        self.preview(d)
        self.assertEqual(self.case.h.context()['revision'],1)
        self.assertFalse(self.case.host.composer.use_context.get())
        d.handoff.save_button.invoke();d.handoff.save_button.invoke();self.case.drain()
        view=self.case.h.context()
        self.assertEqual(view['revision'],2)
        self.assertEqual(view['config']['instructions'],'Local instruction')
        self.assertEqual(view['config']['references'][0]['text'],'Keep BLUE.')
        self.assertEqual(view['reference'],self.c.view()['handoff_receipt']['reference'])
        self.assertIn('UNSAVED',self.c.instructions.get('1.0','end'))
        self.assertEqual(self.case.host.composer.editor.get('1.0','end-1c'),'DRAFT')
        self.assertEqual(sum(v['action']=='save_reviewer_handoff' for v in self.case.client.calls),1)
        self.assertEqual(len(self.calls),1)
        self.assertFalse(self.case.runtime.q.pending()['total'])

    def test_bounded_later_page_default_never_copies_a_previous_page(self):
        self.text='x'*2048+'Final answer only.'
        d=self.answer();d.later.invoke();self.case.drain()
        d.handoff.prepare();self.case.drain()
        self.assertEqual(d.handoff.preview['handoff']['offset'],2048)
        d.handoff.save();self.case.drain()
        self.assertEqual(self.case.h.context()['config']['references'][0]['text'],'Final answer only.')
        self.assertEqual(len(self.calls),1)

    def test_parent_change_blocks_save_and_refresh_cannot_adopt_a_stale_preview(self):
        d=self.answer();self.preview(d)
        self.case.base.choose(self.case.base.b)
        self.assertIn('disabled',d.handoff.save_button.state())
        d.handoff.save()
        self.assertEqual(self.case.h.context()['revision'],0)
        self.case.base.choose(self.case.base.a)
        self.case.save('elsewhere')
        d.handoff.save();self.case.drain()
        self.assertTrue(self.c.view()['handoff_attempt'])
        d.handoff.inspect();self.case.drain()
        self.assertFalse(self.c.view()['handoff_attempt'])
        self.assertEqual(self.case.h.context()['config'],dict(instructions='elsewhere',references=[]))
        self.assertEqual(len(self.calls),1)

    def test_receipts_and_another_read_invalidate_approval(self):
        d=self.answer()
        self.preview(d);d.show_receipts()
        self.assertIn('disabled',d.handoff.save_button.state())
        d.read(0);self.case.drain()
        self.assertIsNone(d.handoff.preview)
        d.handoff.save()
        self.assertEqual(self.case.h.context()['revision'],0)

    def test_closing_before_delivery_keeps_exact_inspection_without_reserving_again(self):
        d=self.answer();self.preview(d)
        d.handoff.save()
        self.assertTrue(self.c.view()['handoff_attempt'])
        attempt=deepcopy(self.c.view()['handoff_attempt'])
        self.assertEqual(self.case.h.context()['revision'],1)
        d.destroy()
        d=self.case.open()
        self.assertNotIn('disabled',d.handoff.inspect_button.state())
        d.handoff.inspect_button.invoke();self.case.drain()
        self.assertFalse(self.c.view()['handoff_attempt'])
        self.assertEqual(self.c.view()['handoff_receipt']['handoff'],attempt['handoff'])
        self.assertEqual(self.c.view()['handoff_receipt']['reference'],self.case.h.context()['reference'])
        self.assertEqual(len(self.calls),1)

    def test_delivered_receipt_with_changed_scope_never_confirms_a_parent_write(self):
        d=self.answer();self.preview(d);d.handoff.save()
        row=self.case.client.result['memory_command_results'][0]['readback']
        row['scope']['chat_id']=self.case.base.b
        self.case.drain()
        self.assertTrue(self.c.view()['handoff_attempt'])
        self.assertIsNone(self.c.view().get('handoff_receipt'))
        d.handoff.inspect();self.case.drain()
        self.assertFalse(self.c.view()['handoff_attempt'])
        self.assertEqual(self.case.h.context()['revision'],1)

    def test_incomplete_parent_save_or_copy_blocks_handoff_until_reconciled(self):
        d=self.answer();self.preview(d)
        for operation in ('attempt','copy_attempt'):
            self.c.view()[operation]=dict(request_id='held')
            d.controls()
            self.assertIn('disabled',d.handoff.save_button.state())
            d.handoff.save()
            self.assertIsNone(d.pending)
            self.c.view()[operation]=None
        self.assertEqual(self.case.h.context()['revision'],0)

    def test_old_controller_has_no_handoff_action(self):
        self.case.host.owner['capabilities'].remove('reviewer_result_handoff')
        self.assertIsNone(self.case.open().handoff)

    def test_highlight_change_in_flight_never_enables_save_for_an_older_span(self):
        d=self.answer()
        d.output.tag_add('sel','1.8','1.18')
        d.handoff.prepare()
        self.assertIsNotNone(d.pending)
        d.output.tag_remove('sel','1.0','end')
        d.output.tag_add('sel','1.0','1.6')
        self.case.drain()
        self.assertIsNone(d.handoff.preview)
        self.assertIn('disabled',d.handoff.save_button.state())
        self.assertEqual(self.case.h.context()['revision'],0)

    def test_unicode_span_and_narrow_focus_leave_no_keyboard_shortcut_to_save(self):
        self.text='🌱 First line\n雪 and sky\nThird line'
        d=self.answer();root=self.case.base.window
        root.attributes('-alpha',0.0);root.geometry('900x700+25000+25000');root.deiconify()
        d.attributes('-alpha',0.0);d.geometry('440x530+25000+25000');d.deiconify()
        root.update()
        d.output.tag_add('sel','2.0','2.end')
        d.handoff.preview_button.invoke();self.case.drain()
        self.assertEqual(d.handoff.text,'雪 and sky')
        self.assertNotEqual(d.focus_get(),d.handoff.save_button)
        self.assertEqual(self.case.h.context()['revision'],0)
        d.reviews.reveal(d.handoff.save_button);root.update()
        button=d.handoff.save_button
        self.assertTrue(button.winfo_ismapped())
        self.assertLessEqual(button.winfo_rootx()+button.winfo_width(),d.winfo_rootx()+d.winfo_width())
        self.assertLessEqual(button.winfo_rooty()+button.winfo_height(),d.winfo_rooty()+d.winfo_height())
        button.invoke();self.case.drain()
        self.assertEqual(self.case.h.context()['config']['references'][0]['text'],'雪 and sky')
