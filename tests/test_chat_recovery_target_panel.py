"""Synthetic Tk host, real owner inspection and separate recovery decisions."""
import os
from unittest import TestCase,skipUnless

from tests import test_chat_workspace_panel as panels
from tests import test_chat_reviewer_panel as reviewers
from tests import test_chat_edit_panel as edits


def open_record(test,host,drain,kind='input',match=None):
    overview=host.open_recovery()
    overview.withdraw()
    overview.refresh.invoke();drain()
    test.assertIsNotNone(overview.page,host.status.get())
    idx=next(i for i,row in enumerate(overview.page['rows']) if row['kind']==kind and
             (match is None or match(row)))
    overview.table.selection_set(str(idx));overview.select()
    test.assertNotIn('disabled',overview.open_button.state())
    overview.open_button.invoke()
    panel=overview.target_frame
    test.assertIsNotNone(panel,host.status.get())
    return panel


class TargetPanelTests(TestCase):
    def setUp(self):
        self.b=panels.WorkspaceTests();self.b.setUp();self.addCleanup(self.b.doCleanups)
        self.b.load();self.b.choose(self.b.a)
        self.h=self.b.pane;self.c=self.h.composer
        self.t=self.b.base.base;self.calls=self.b.client.calls

    def open(self):
        return open_record(self,self.h,self.b.drain)

    def cold(self,uncertain=False):
        row=self.t.enqueue(text='NEVER DISPLAY')[0]
        if uncertain:
            self.claim=self.t.q.claim(row['entry_id'],row['version'])
            self.addCleanup(self.claim.close)
        self.t.q.close()
        return row

    def acquire(self,d):
        d.open_button.invoke();d.open_button.invoke()
        self.b.drain()
        self.assertEqual(d.stage,'opened',self.h.status.get())

    def test_disclosure_and_back_have_no_lease_or_run(self):
        row=self.cold()
        before=self.t.q.path.read_bytes()
        d=self.open()
        self.assertIn('all its saved inputs',d.note.get())
        self.assertNotIn('NEVER DISPLAY',d.details.get('1.0','end'))
        self.assertEqual(self.calls[-1]['action'],'recovery_overview')
        d.leave()
        self.assertIsNone(self.h.recovery_view.target_frame)
        self.assertEqual(self.h.recovery_view.selected()['entry_id'],row['entry_id'])
        self.assertEqual(self.t.q.path.read_bytes(),before)
        self.assertTrue(self.t.q.closed)
        self.assertFalse(self.t.calls)

    def test_hold_open_then_one_explicit_retry_then_separate_run(self):
        row=self.cold()
        self.c.editor.insert('1.0','Preserve my draft');self.b.window.update()
        count=len(self.calls)
        d=self.open();self.acquire(d)
        self.assertEqual(list(self.c.queue.selection()),[row['entry_id']])
        self.assertEqual(self.c.chat_state()['rows'][row['entry_id']]['phase'],'held')
        self.assertEqual(self.c.editor.get('1.0','end-1c'),'Preserve my draft')
        self.assertIn('disabled',self.c.run_button.state())
        d.retry.invoke()
        d.back.invoke()
        self.assertEqual(d.stage,'opened')
        d.retry.invoke()
        self.assertEqual(d.stage,'confirm')
        d.confirm.invoke();d.confirm.invoke()
        self.b.drain()
        self.assertEqual(d.stage,'done',self.h.status.get())
        self.assertEqual([r['action']for r in self.calls[count:]],['recovery_overview','open_recovery_target','retry_input'])
        self.assertEqual(d.row['attempt'],2)
        self.assertEqual(d.row['phase'],'queued')
        self.assertFalse(self.t.calls)
        self.assertEqual(self.c.editor.get('1.0','end-1c'),'Preserve my draft')
        d.leave()
        self.c.run_selected();self.c.run_selected();self.b.drain()
        self.assertEqual(len(self.t.calls),1)
        self.assertEqual(self.t.calls[0]['payload']['messages'][-1]['content'],'NEVER DISPLAY')

    def test_uncertain_needs_deliberate_ack_and_back_resets_it(self):
        self.cold(True)
        d=self.open();self.acquire(d)
        d.choose('retry_input')
        self.assertTrue(d.needs_ack())
        self.assertIn('disabled',d.confirm.state())
        d.commit()
        self.assertIsNone(self.h.pending)
        d.warning.invoke();d.leave();d.choose('retry_input')
        self.assertFalse(d.ack.get())
        d.warning.invoke();d.commit();self.b.drain()
        self.assertTrue(self.calls[-1]['allow_uncertain'])
        self.assertEqual(d.row['attempt'],2)
        self.assertFalse(self.t.calls)

    def test_cancel_uses_only_the_selected_item_and_no_automatic_followup(self):
        first=self.t.enqueue(request='A')[0];second=self.t.enqueue(request='B')[0]
        d=open_record(self,self.h,self.b.drain,match=lambda r:r['entry_id']==second['entry_id'])
        self.acquire(d)
        self.assertIn('disabled',d.retry.state())
        d.cancel.invoke();d.confirm.invoke();d.commit();self.b.drain()
        self.assertEqual(d.stage,'done')
        self.assertEqual(d.row['phase'],'cancelled')
        self.assertEqual([r['entry_id'] for r in self.t.q.pending()['entries']],[first['entry_id']])
        self.assertFalse(self.t.calls)

    def test_retired_or_closed_window_rejects_late_acquisition(self):
        self.cold()
        d=self.open()
        self.b.client.hold=True
        d.acquire();self.b.choose(self.b.b);self.b.choose(self.b.a)
        self.b.client.hold=False
        self.b.drain()
        self.assertEqual(d.stage,'retired')
        self.assertFalse(self.c.chat_state()['rows'])
        self.assertIsNone(d.row)
        self.assertFalse(self.t.calls)

    def test_unknown_retry_receipt_requires_fresh_inspection_without_repeating_it(self):
        self.cold()
        d=self.open();self.acquire(d);d.choose('retry_input');d.commit()
        self.b.client.result={'terminal':False}
        self.b.drain()
        self.assertIsNone(self.h.owner)
        self.assertEqual(d.stage,'retired')
        self.assertIn('unconfirmed',d.title.get())
        self.assertIn(d.row['entry_id'],d.details.get('1.0','end'))
        count=len(self.calls)
        d.commit()
        self.assertEqual(len(self.calls),count)
        current=self.t.catalog.open_inputs(self.b.a)
        self.assertEqual(current.pending()['entries'][0]['attempt'],2)
        self.assertFalse(self.t.calls)

    def test_queue_changed_after_confirmation_screen_blocks_open(self):
        self.t.enqueue()
        d=self.open()
        self.t.enqueue(request='changed')
        d.acquire();self.b.drain()
        self.assertEqual(d.stage,'retired')
        self.assertEqual(self.t.q.pending()['total'],2)
        self.assertIn('changed',self.h.status.get())
        self.assertFalse(self.t.calls)

    def test_changed_action_receipt_cannot_unlock_another_retry(self):
        self.cold()
        d=self.open();self.acquire(d);d.choose('retry_input');d.commit()
        self.b.client.result['memory_command_results'][0]['readback']['attempt']=9
        self.b.drain()
        self.assertEqual(d.stage,'retired')
        self.assertIsNone(self.h.owner)
        self.assertFalse(self.c.rows_current())
        self.assertFalse(self.t.calls)

    def test_old_controller_keeps_history_and_tab_navigation(self):
        self.t.enqueue()
        self.h.owner['capabilities'].remove('open_recovery_target')
        d=self.h.open_recovery();d.withdraw();d.refresh.invoke();self.b.drain()
        self.assertIn('disabled',d.open_button.state())
        self.assertNotIn('disabled',d.goto.state())
        d.goto.invoke()
        self.assertEqual(self.h.tabs.select(),str(self.c))

    def test_narrow_open_warning_focus_and_confirmation_are_separate(self):
        self.cold(True)
        w=self.b.window;w.attributes('-alpha',0.0);w.geometry('850x650+25000+25000');w.deiconify()
        v=self.h.open_recovery();v.attributes('-alpha',0.0)
        v.geometry('440x490+25000+25000');v.deiconify();v.refresh.invoke()
        self.b.drain();w.update()
        def check(*widgets):
            for x in widgets:
                self.assertTrue(x.winfo_ismapped(),str(x))
                self.assertLessEqual(x.winfo_rootx()+x.winfo_width(),v.winfo_rootx()+v.winfo_width())
                self.assertLessEqual(x.winfo_rooty()+x.winfo_height(),v.winfo_rooty()+v.winfo_height())
        check(v.open_button,v.goto,v.locate_button,v.detail)
        v.open_button.focus_force();w.update();v.open_button.event_generate('<space>');w.update()
        d=v.target_frame
        check(d.back,d.open_button,d.details)
        self.acquire(d);w.update();check(d.retry,d.cancel,d.back)
        d.retry.invoke();w.update()
        check(d.back,d.confirm,d.warning,d.details)
        self.assertGreater(d.details.winfo_height(),60)
        self.assertIn('disabled',d.confirm.state())
        self.assertIsNot(d.focus_get(),d.confirm)
        d.back.focus_force();w.update();d.back.event_generate('<Escape>');w.update()
        self.assertIsNone(self.h.recovery_view)
        self.assertFalse(self.t.calls)
        self.assertFalse(self.b.errors)


class RelatedViewTests(TestCase):
    def test_reviewer_target_is_bound_without_listing_siblings_or_running(self):
        t=reviewers.ReviewerPanelTests();t.setUp();self.addCleanup(t.doCleanups)
        window=t.open()
        row=t.create()
        calls=len(t.client.calls)
        d=open_record(self,t.host,t.base.drain,'reviewer')
        d.acquire();t.base.drain()
        self.assertIsNone(t.host.recovery_view,t.host.status.get())
        self.assertEqual(window.selected['child_id'],row['child_id'])
        self.assertEqual(window.tabs.select(),str(window.reviews))
        self.assertEqual(window.tree.selection(),(row['worker_id'],))
        self.assertEqual(len(t.client.calls),calls)
        self.assertFalse(t.runtime.calls)

    @skipUnless(os.name=='nt','Windows scoped edit')
    def test_proposal_inspection_does_not_grant_preview_apply_or_consume_a_review(self):
        t=edits.EditPanelTests();t.setUp();self.addCleanup(t.doCleanups)
        t.b.generate()
        original=t.b.target.read_bytes()
        d=open_record(self,t.host,t.drain,'edit')
        d.acquire();t.drain()
        self.assertIsNone(t.host.recovery_view,t.host.status.get())
        review=t.c.edit_review
        self.assertEqual(review.reference,t.b.reference)
        self.assertIsNone(review.review)
        self.assertIn('disabled',review.apply_button.state())
        d=open_record(self,t.host,t.drain,'edit')
        d.acquire()
        self.assertIn('existing edit review',d.note.get())
        self.assertIs(t.c.edit_review,review)
        self.assertEqual(t.b.target.read_bytes(),original)
        self.assertEqual(t.client.calls[-1]['action'],'recovery_overview')
