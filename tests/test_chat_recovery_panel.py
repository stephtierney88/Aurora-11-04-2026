"""Guarded Tk checks with the actual Chat owner and a synthetic receipt transport."""
from unittest import TestCase

from tests import test_chat_workspace_panel as fixtures


class RecoveryWindowTests(TestCase):
    def setUp(self):
        self.b=fixtures.WorkspaceTests()
        self.b.setUp()
        self.addCleanup(self.b.doCleanups)
        self.b.load();self.b.choose(self.b.a)
        self.p=self.b.pane
        self.rt=self.b.base.base
        self.log=self.b.client.calls
        self.window=self.b.window

    def open(self):
        d=self.p.open_recovery()
        self.assertIsNotNone(d)
        d.withdraw()
        return d

    def load(self):
        d=self.open()
        d.refresh.invoke()
        self.b.drain()
        self.assertIsNotNone(d.page,self.p.status.get())
        return d

    def enqueue(self,i=0):
        return self.rt.enqueue(request='row-'+str(i),text='PRIVATE BODY '+str(i))[0]

    def test_inert_single_view_and_empty_chat(self):
        self.b.choose(self.b.b)
        start=len(self.log)
        self.p.recovery_button.invoke()
        d=self.p.recovery_view
        self.assertIs(self.open(),d)
        self.assertEqual(len(self.log),start)
        self.assertIsNone(d.page)
        d.refresh.invoke();self.b.drain()
        self.assertEqual(d.page['rows'],[])
        self.assertIn('No retained',d.summary.get())
        self.assertIn('disabled',d.goto.state())
        self.assertNotIn(self.b.b,self.rt.catalog._inputs)
        d.close_button.invoke()
        self.assertIsNone(self.p.recovery_view)
        self.assertFalse(self.rt.calls)

    def test_held_prediction_and_show_message_do_not_open_queue(self):
        row=self.enqueue()
        path=self.rt.q.path
        self.rt.q.close()
        old=path.read_bytes()
        start=len(self.log)
        self.p.tabs.select(self.p.history)
        d=self.load()
        self.assertIn('Queue unopened',d.summary.get())
        self.assertIn('held',d.hint.get())
        self.assertEqual(d.selected()['entry_id'],row['entry_id'])
        self.assertNotIn('PRIVATE',d.detail.get('1.0','end'))
        self.assertEqual(d.selected()['status'],'held_on_open')
        d.goto.invoke();self.window.update()
        self.assertEqual(self.p.tabs.select(),str(self.p.composer))
        self.assertIsNone(self.p.recovery_view)
        self.assertEqual([item['action'] for item in self.log[start:]],['recovery_overview'])
        self.assertEqual(old,path.read_bytes())
        self.assertTrue(self.rt.q.closed)
        self.assertFalse(self.rt.calls)

    def test_late_selection_and_closed_view_cannot_retarget_receipts(self):
        self.enqueue()
        d=self.open()
        self.b.client.hold=True
        d.refresh.invoke()
        self.b.choose(self.b.b);self.b.choose(self.b.a)
        self.b.client.hold=False
        self.b.drain()
        self.assertTrue(d.retired)
        self.assertIsNone(d.page)
        self.assertIn('disabled',d.refresh.state())
        newer=self.open()
        newer.refresh.invoke();newer.destroy()
        self.b.drain()
        self.assertIsNone(self.p.recovery_view)
        self.assertEqual(self.p.selected,self.b.a)
        self.assertFalse(self.rt.calls)

    def test_pages_keep_exact_version_including_previous_first_page(self):
        for i in range(21):self.enqueue(i)
        d=self.load()
        first=d.page
        self.assertEqual(first['next_offset'],20)
        d.more.invoke();self.b.drain()
        self.assertEqual(len(d.table.get_children()),1)
        self.assertEqual(d.page['version'],first['version'])
        d.previous.invoke();self.b.drain()
        self.assertEqual(self.log[-1]['version'],first['version'])
        self.assertEqual(d.page,first)
        d.more.invoke();self.b.drain()
        self.enqueue(21)
        count=len(self.log)
        d.previous.invoke();self.b.drain()
        self.assertEqual(len(self.log),count+1)
        self.assertIsNone(d.page)
        self.assertTrue(d.retired)
        self.assertFalse(d.table.get_children())
        self.assertIn('evidence changed',self.p.status.get())
        self.assertFalse(self.rt.calls)

    def test_wrong_response_or_live_action_flags_invalidate_the_display(self):
        self.enqueue()
        for field,value in [('scope',{}),('model_request',True),('counts',{}),('version','bad')]:
            with self.subTest(field=field):
                d=self.open()
                d.refresh.invoke()
                self.b.client.result['memory_command_results'][0]['readback'][field]=value
                self.b.drain()
                self.assertTrue(d.retired)
                self.assertIsNone(d.page)
                self.assertFalse(d.table.get_children())
                d.destroy()
                self.b.load();self.b.choose(self.b.a)
        self.assertFalse(self.rt.calls)

    def test_snapshot_navigation_changes_tab_only(self):
        history=self.rt.catalog.open_history(self.b.a)
        history.save_context(dict(instructions='NEVER_INCLUDE',references=[]),
             expected_version=history.context()['version'],request_id='seed')
        d=self.load()
        self.assertEqual(d.selected()['status'],'saved_context')
        self.assertNotIn('NEVER_INCLUDE',str(d.page))
        count=len(self.log)
        d.goto.invoke();self.window.update()
        self.assertEqual(self.p.tabs.select(),str(self.p.context_editor))
        self.assertEqual(len(self.log),count)
        self.assertFalse(self.rt.calls)

    def test_no_control_for_legacy_controllers_and_reviewers(self):
        previous=self.p.owner['capabilities']
        self.p.owner['capabilities']=[c for c in previous if c!='recovery_overview']
        self.p.controls()
        self.assertIn('disabled',self.p.recovery_button.state())
        self.assertIsNone(self.p.open_recovery())
        self.p.owner['capabilities']=previous
        self.p.rows[self.b.a]['managed_reviewer']={'parent_id':self.b.b}
        self.p.controls()
        self.assertIn('disabled',self.p.recovery_button.state())
        self.assertIsNone(self.p.open_recovery())

    def test_narrow_mapped_keyboard_detail_and_escape(self):
        self.enqueue()
        self.window.attributes('-alpha',0.0);self.window.geometry('880x660+25000+25000')
        self.window.deiconify()
        d=self.open()
        d.attributes('-alpha',0.0);d.geometry('440x490+25000+25000');d.deiconify()
        d.refresh.invoke();self.b.drain()
        self.window.update()
        for w in (d.refresh,d.previous,d.more,d.close_button,d.table,d.detail,d.goto):
            self.assertTrue(w.winfo_ismapped(),str(w))
            self.assertLessEqual(w.winfo_rootx()+w.winfo_width(),d.winfo_rootx()+d.winfo_width(),str(w))
            self.assertLessEqual(w.winfo_rooty()+w.winfo_height(),d.winfo_rooty()+d.winfo_height(),str(w))
        self.assertGreaterEqual(d.table.winfo_height(),45)
        self.assertGreaterEqual(d.detail.winfo_height(),40)
        d.table.focus_force();self.window.update()
        d.table.event_generate('<Return>');self.window.update()
        self.assertIs(d.focus_get(),d.detail)
        d.detail.event_generate('<Tab>');self.window.update()
        self.assertIs(d.focus_get(),d.goto)
        d.goto.event_generate('<Escape>');self.window.update()
        self.assertIsNone(self.p.recovery_view)
        self.assertFalse(self.b.errors)
        self.assertFalse(self.rt.calls)
