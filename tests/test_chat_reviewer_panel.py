"""Guarded Tk client, synthetic receipt transport and real temporary reviewer owners."""
from unittest import TestCase
from unittest.mock import patch

from tests import test_chat_workspace_panel as panels
from tests import test_chat_reader_runtime as reader


class ReviewerPanelTests(TestCase):
    def setUp(self):
        self.base=panels.WorkspaceTests()
        self.base.setUp()
        self.addCleanup(self.base.doCleanups)
        self.base.load()
        self.base.choose(self.base.a)
        self.host=self.base.pane
        self.rt=self.base.base.rt
        self.runtime=self.base.base.base
        self.h=self.runtime.catalog.open_history(self.base.a)
        self.client=panels.Client(self.rt)
        self.cancel=panels.Client(self.rt)
        self.dialog=None

    def open(self):
        self.dialog=self.host.open_reviewers(client=self.client,stop_client=self.cancel)
        self.assertIsNotNone(self.dialog)
        self.dialog.withdraw()
        self.base.window.update()
        self.assertFalse(self.base.errors)
        return self.dialog

    def drain(self):
        d=self.dialog
        for _ in range(8):
            self.base.window.update()
            if d._timer:
                d.after_cancel(d._timer)
                d._timer=None
            if d.pending or d.stopping:d.poll()
            self.base.drain()
            if not d.pending and not d.stopping and not self.host.pending:break
        self.base.window.update()
        self.assertFalse(self.base.errors)
        self.assertFalse(d.pending or d.stopping or self.host.pending)

    def objective(self):
        self.dialog.objective.insert('1.0','List the evidence in scope.')
        self.base.window.update()

    def preview(self):
        d=self.dialog
        self.objective()
        d.preview_button.invoke()
        self.drain()
        self.assertIsNotNone(d.ticket,d.status.get())

    def create(self):
        d=self.dialog
        self.preview()
        d.create_button.invoke()
        d.create_button.invoke()
        self.drain()
        self.assertTrue(d.created,d.status.get())
        return d.selected

    def save(self, text='EXPLICIT', key='initial'):
        return self.h.save_context(dict(instructions=text,references=[]),expected_version=self.h.context()['version'],
                                   request_id=key)['context']

    def seed(self, text):
        v,_,_=self.runtime.enqueue(text=text)
        value=self.h.record_input(v['entry_id'],v['version'])
        self.runtime.q.cancel(v['entry_id'],v['version'])
        return value

    def test_disabled_on_old_controller_and_no_request_on_open_or_reuse(self):
        caps=self.host.owner['capabilities']
        self.host.owner['capabilities']=[]
        self.host.controls()
        self.assertTrue(self.host.reviewers_button.instate(['disabled']))
        self.assertIsNone(self.host.open_reviewers())
        self.host.owner['capabilities']=caps
        d=self.open()
        self.assertIs(self.host.open_reviewers(),d)
        self.assertFalse(self.client.calls)
        self.assertIsNone(d.grab_current())
        self.assertFalse(d.material.excerpts or d.material.snapshot)
        self.assertTrue(d.create_button.instate(['disabled']))

    def test_preview_edits_revoke_ticket_and_unsupported_transport_refuses(self):
        d=self.open()
        d.route.set('API')
        self.preview()
        self.assertIn('API (reviewer override)', d.preview_output.get('1.0','end'))
        d.route.set('Subscription')
        self.assertFalse(d.ticket)
        d.create()
        self.assertEqual(len(self.client.calls),1)
        d.preview()
        self.drain()
        self.assertIn('Subscription',d.preview_output.get('1.0','end'))
        d.advanced.set(True)
        d.limits['model_requests'].set('4')
        d.preview()
        self.assertIn('limit',d.status.get())
        self.assertFalse(d.ticket)
        self.assertEqual(self.runtime.catalog.list_chats()['total'],2)

    def test_saved_version_and_selected_unicode_passage_reach_only_new_child(self):
        old=self.save()
        self.save('LATER','updated')
        source=self.seed('left🚀chosen  tail')
        d=self.open()
        picker=d.material
        picker.load_button.invoke()
        self.drain()
        picker.tree.selection_set(old['reference']['event_id'])
        picker.select()
        picker.read_button.invoke()
        self.assertEqual(picker.snapshot['revision'],1)
        picker.tree.selection_set(source['event_id'])
        picker.select()
        picker.read_button.invoke()
        self.drain()
        picker.text.tag_add('sel','1.0 + 5 chars','1.0 + 11 chars')
        picker.include.invoke()
        picker.include.invoke()
        self.assertEqual(len(picker.excerpts),1)
        target=self.create()
        actual=self.runtime.catalog.open_history(target['child_id']).context()['config']
        self.assertEqual(actual['instructions'],'EXPLICIT')
        self.assertEqual(actual['references'][0]['text'],'chosen')
        self.assertEqual(self.h.context()['config']['instructions'],'LATER')
        self.assertFalse(self.runtime.calls)

    def test_exact_second_excerpt_and_context_opt_out(self):
        self.save()
        source=self.seed('A'*2048+'END')
        d=self.open()
        p=d.material
        p.latest_button.invoke()
        self.drain()
        self.assertIsNotNone(p.snapshot)
        p.remove_snapshot.invoke()
        p.load(0)
        self.drain()
        p.tree.selection_set(source['event_id'])
        p.select()
        p.inspect()
        self.drain()
        p.next_text.invoke()
        self.drain()
        p.include.invoke()
        self.assertEqual(p.ranges()[0]['offset'],2048)
        r=self.create()
        actual=self.runtime.catalog.open_history(r['child_id']).context()['config']
        self.assertEqual(actual['instructions'],'')
        self.assertEqual(actual['references'][0]['text'],'END')

    def test_late_original_after_selection_change_cannot_be_copied(self):
        original=self.seed('Original')
        new=self.save()
        d=self.open()
        p=d.material
        p.load(0)
        self.drain()
        p.tree.selection_set(original['event_id'])
        p.select()
        p.inspect()
        p.tree.selection_set(new['reference']['event_id'])
        p.select()
        self.drain()
        self.assertIsNone(p.original)
        self.assertIn('Selection changed',d.status.get())
        self.assertTrue(p.include.instate(['disabled']))

    def test_double_create_nested_tree_and_managed_controls(self):
        c=self.host.composer
        c.editor.insert('1.0','Personal draft')
        d=self.open()
        r=self.create()
        child=r['child_id']
        self.assertEqual([v['action'] for v in self.client.calls].count('create_reviewer'),1)
        self.assertEqual(self.host.tree.parent(child),self.base.a)
        self.assertTrue(self.host.tree.item(self.base.a,'open'))
        self.assertEqual(self.host.selected,self.base.a)
        self.assertEqual(self.runtime.catalog.list_chats()['total'],3)
        self.assertTrue(d.create_button.instate(['disabled']))
        self.base.choose(child)
        self.assertTrue(c.send_button.instate(['disabled']))
        self.assertTrue(self.host.settings_editor.save_button.instate(['disabled']))
        self.assertTrue(self.host.context_editor.save_button.instate(['disabled']))
        self.assertFalse(self.host.submit('run_reader',chat_id=child,entry_id=r['entry_id'],version=r['input_version'],timeout=2))
        self.assertIs(self.host.open_reviewers(),d)
        self.drain()
        self.assertEqual(d.selected['worker_id'],r['worker_id'])
        self.base.choose(self.base.a)
        self.assertEqual(c.editor.get('1.0','end-1c'),'Personal draft')
        self.assertFalse(self.runtime.calls)

    def test_parent_change_cannot_retarget_pending_create_or_clear_other_draft(self):
        d=self.open()
        self.preview()
        d.create()
        self.base.choose(self.base.b)
        self.host.composer.editor.insert('1.0','Unrelated')
        self.drain()
        self.assertEqual(d.selected['parent_id'],self.base.a)
        self.assertEqual(self.host.selected,self.base.b)
        self.assertEqual(self.host.composer.editor.get('1.0','end-1c'),'Unrelated')
        self.assertFalse(self.runtime.calls)

    def test_controller_change_retires_previous_preview(self):
        d=self.open()
        self.preview()
        self.host.owner['owner_id']='replacement'
        d.controls()
        self.assertTrue(d.create_button.instate(['disabled']))
        d.create()
        self.assertEqual(len(self.client.calls),1)
        self.assertIn('unavailable',d.status.get())

    def test_changed_draft_while_preview_in_flight_and_foreign_receipt_are_discarded(self):
        d=self.open()
        self.objective()
        d.preview()
        d.objective.insert('end',' changed')
        self.drain()
        self.assertIsNone(d.ticket)
        d.preview()
        self.client.result['memory_command_results'][0]['readback']['parent_id']=self.base.b
        self.drain()
        self.assertIsNone(d.ticket)
        self.assertEqual(self.runtime.catalog.list_chats()['total'],2)

    def test_result_paging_after_close_and_draft_and_parent_preservation(self):
        d=self.open()
        before=self.h.inspect()['head_hash']
        seen=[]
        def transport(packet,token):
            seen.append(packet['auth']['mode'])
            return reader.response(reader.final('first'+'*'*2043+'last')),packet['auth']['mode'],'synthetic'
        self.rt.perform_model_http_request=transport
        d.route.set('Subscription')
        self.create()
        d.run_button.invoke()
        d.run_button.invoke()
        self.drain()
        self.assertEqual(d.selected['status'],'accepted_result',d.status.get())
        d.close_button.invoke()
        self.drain()
        self.assertEqual(d.selected['status'],'closed')
        d.read_button.invoke()
        self.drain()
        self.assertEqual(len(d.output.get('1.0','end-1c')),2048)
        d.later.invoke()
        self.drain()
        self.assertEqual(d.output.get('1.0','end-1c'),'last')
        d.earlier.invoke()
        self.drain()
        self.assertTrue(d.output.get('1.0','end-1c').startswith('first'))
        self.assertEqual(seen,['openai_chatgpt'])
        self.assertEqual(self.h.inspect()['head_hash'],before)
        d.evidence.invoke()
        self.assertIn('answer_sha256',d.output.get('1.0','end'))
        self.assertIsNone(d.answer)

    def test_unconfirmed_create_is_not_replayed_and_existing_row_is_discoverable(self):
        d=self.open()
        self.preview()
        d.create()
        self.client.result={'terminal':False}
        self.drain()
        d.create()
        self.assertEqual(len(self.client.calls),2)
        self.assertIn('unconfirmed',d.status.get())
        d.refresh()
        self.drain()
        self.assertEqual(d.selected['status'],'queued')
        self.assertTrue(d.created)
        self.assertTrue(d.new_button.instate(['!disabled']))
        self.assertEqual(self.runtime.catalog.list_chats()['total'],3)
        self.assertFalse(self.runtime.calls)

    def test_close_window_abandons_only_observer_and_queued_stop_is_exact(self):
        d=self.open()
        row=self.create()
        d.inspect()
        d.dismiss()
        self.base.window.update()
        self.assertFalse(self.host.reviewer_views)
        self.assertFalse(d._timer)
        self.assertTrue(self.runtime.catalog.open_inputs(row['child_id']).pending()['total'])
        d=self.open()
        d.refresh()
        self.drain()
        d.stop_button.invoke()
        self.drain()
        self.assertEqual(d.selected['status'],'cancelled')
        d.close_button.invoke()
        self.drain()
        self.assertEqual(d.selected['status'],'closed')
        self.assertFalse(self.runtime.calls)

    def test_incomplete_metadata_remains_browsable(self):
        entry=self.host.rows[self.base.a]
        entry.update(status='uncertain',metadata=None)
        self.host.render_tree()
        self.host.render_detail()
        self.host.inspect_selected()
        self.assertIn('incomplete',self.host.status.get())
        self.assertIn('Unconfirmed',self.host.tree.item(self.base.a,'text'))
        self.assertFalse(self.host.reviewers_available())

    def test_keyboard_focus_cannot_chain_preview_create_and_run(self):
        d=self.open()
        with patch.object(d.create_button,'focus_set') as create_focus, \
             patch.object(d.run_button,'focus_set') as run_focus, \
             patch.object(d.tree,'focus_set') as row_focus:
            self.create()
        create_focus.assert_not_called()
        run_focus.assert_not_called()
        row_focus.assert_called()
        self.assertEqual(d.selected['status'],'queued')
        self.assertFalse(self.runtime.calls)

    def test_form_stays_frozen_after_create_and_new_review_is_explicit(self):
        d=self.open()
        self.create()
        old=d.request_id
        self.assertTrue(d.name_entry.instate(['disabled']))
        self.assertEqual(d.objective['state'],'disabled')
        d.reset()
        self.base.window.update()
        self.assertFalse(d.created or d.ticket)
        self.assertNotEqual(d.request_id,old)
        self.assertEqual(d.objective.get('1.0','end-1c'),'')
        self.assertEqual(d.objective['state'],'normal')
        self.assertTrue(d.create_button.instate(['disabled']))
        self.assertFalse(self.runtime.calls)
