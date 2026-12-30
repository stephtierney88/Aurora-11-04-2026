"""Guarded Tk project workflow. Only local fixture Chats and their synthetic operator."""
import unittest

from tests import test_chat_workspace_panel as fixtures
from tests.test_chat_project_shelves import pin,ref


class ProjectPanelTests(unittest.TestCase):
    def setUp(self):
        self.b=fixtures.WorkspaceTests()
        self.b.setUp()
        self.addCleanup(self.b.doCleanups)
        self.app=self.b.pane
        self.editor=self.app.context_editor
        self.root=self.b.window
        self.runtime=self.b.base.base
        self.a,self.dest=self.b.a,self.b.b
        self.source=self.runtime.catalog.open_history(self.a)
        self.saved=self.put(self.source,'Private instructions',[ref('Checklist','x'*2048+'!'),ref('Secret','Other')])
        self.b.load()
        self.b.choose(self.a)

    @staticmethod
    def put(history,instructions,refs,key='seed'):
        return history.save_context(dict(instructions=instructions,references=refs),
            expected_version=history.context()['version'],request_id=key)['context']

    def open(self,chat=None):
        if chat:self.b.choose(chat)
        d=self.editor.open_projects()
        self.assertIsNotNone(d)
        d.withdraw()
        self.update()
        return d

    def update(self):
        self.root.update()
        self.assertFalse(self.b.errors)

    def drain(self,d,stage=None):
        self.b.drain()
        self.update()
        if stage:self.assertEqual(d.stage,stage,self.app.status.get())
        self.assertFalse(self.runtime.calls)

    def seed(self,exclude=False):
        plan=dict(shelf_id=None,expected_version=None,name='Art',members=[self.dest],
            items=[pin(self.a,self.saved,0,exclude=[self.dest] if exclude else []),
                   pin(self.a,self.saved,1,exclude=[self.dest])],withdraw=False)
        fields=dict(chat_id=self.a,request_id='first',shelf_plan=plan)
        pv=self.b.base.call('preview_project_shelf',**fields)['readback']
        result=self.b.base.call('save_project_shelf',**fields,review_sha256=pv['review_sha256'])
        self.assertTrue(result['success'],result)
        return pv

    def details(self,chat=None):
        d=self.open(chat or self.dest)
        d.refresh.invoke()
        self.drain(d,'index')
        d.open_button.invoke()
        self.drain(d,'detail')
        return d

    def copy_review(self):
        self.seed()
        d=self.details()
        d.include_button.invoke()
        d.review_button.invoke()
        self.drain(d,'review')
        return d

    def draft(self):
        d=self.open()
        d.new_button.invoke()
        self.assertEqual(d.stage,'draft')
        e=d.draft
        e.name.set('Research notes')
        e.members_button.invoke()
        self.drain(d,'members')
        d.select(e.people,self.dest)
        self.update()
        e.toggle_button.invoke()
        self.assertEqual(e.members,[self.dest])
        e.done_button.invoke()
        e.add_button.invoke()
        e.load_button.invoke()
        self.drain(d,'sources')
        e.read_button.invoke()
        self.drain(d,'read')
        self.assertIn('Checklist',d.text.get('1.0','end'))
        d.back.invoke()
        e.pin_button.invoke()
        e.pin_button.invoke()
        self.assertIn('already',d.status.get())
        e.done_button.invoke()
        self.update()
        self.assertEqual(len(e.pins),1)
        return d,e

    def test_open_is_inert_no_modal_or_automatic_read(self):
        count=len(self.b.client.calls)
        d=self.open()
        self.assertIs(d,self.editor.open_projects())
        self.assertIsNone(d.grab_current())
        self.assertEqual(len(self.b.client.calls),count)
        d.refresh.invoke()
        self.drain(d)
        self.assertIn('No projects',d.status.get())
        self.assertIn('disabled',d.open_button.state())
        self.assertEqual(self.b.client.calls[-1]['action'],'project_shelves')

    def test_full_draft_publication_priority_and_exclusion_removal_and_withdrawal(self):
        d,e=self.draft()
        e.edit_button.invoke()
        self.update()
        e.rank.set('9')
        e.exclude_button.invoke()
        e.done_button.invoke()
        e.review_button.invoke()
        self.drain(d,'review')
        text=d.text.get('1.0','end')
        self.assertIn('Priority 9',text)
        self.assertIn('Excluded',text)
        self.assertIn('Earlier builds',text)
        self.assertNotIn('Private instructions',text)
        self.assertFalse(self.runtime.catalog._projects)
        d.confirm.invoke();d.commit()
        self.drain(d,'receipt')
        self.assertEqual(self.runtime.catalog._project_writes,1)
        d.destroy()
        d=self.details()
        self.assertFalse(d.detail['items'])
        self.assertNotIn('Secret',str(d.detail))
        d.destroy()
        d=self.details(self.a)
        d.edit_button.invoke()
        e=d.draft
        e.edit_button.invoke()
        self.update()
        e.exclude_button.invoke()
        e.done_button.invoke()
        e.review_button.invoke()
        self.drain(d,'review')
        d.confirm.invoke()
        self.drain(d,'receipt')
        d.destroy()
        d=self.details()
        self.assertEqual(len(d.items),1)
        self.assertIsNone(d.detail['plan'])
        d.destroy()
        d=self.details(self.a)
        d.withdraw_button.invoke()
        self.drain(d,'review')
        self.assertIn('Withdraw this whole shelf',d.text.get('1.0','end'))
        d.confirm.invoke()
        self.drain(d,'receipt')
        self.assertIn('withdrawn',d.status.get())
        d.destroy()
        d=self.open(self.dest)
        d.refresh.invoke()
        self.drain(d,'index')
        self.assertEqual(d.listing['total'],0)

    def test_read_local_and_source_then_allow_only_deliberate_replacement(self):
        self.seed()
        h=self.runtime.catalog.open_history(self.dest)
        self.put(h,'Keep this',[ref('Checklist','previous')])
        d=self.details()
        d.local_button.invoke()
        self.drain(d,'read')
        self.assertIn('previous',d.text.get('1.0','end'))
        d.back.invoke()
        self.update()
        d.read_button.invoke()
        self.drain(d,'read')
        self.assertTrue(d.text.get('1.0','end-1c').endswith('x'*2048))
        d.more.invoke()
        self.drain(d,'read')
        self.assertTrue(d.text.get('1.0','end-1c').endswith('!'))
        d.back.invoke()
        self.update()
        d.include_button.invoke()
        d.review_button.invoke()
        self.drain(d,'review')
        self.assertIn('disabled',d.confirm.state())
        d.commit()
        self.assertIsNone(self.app.pending)
        d.back.invoke()
        self.update()
        d.replace_button.invoke()
        d.review_button.invoke()
        self.drain(d,'review')
        self.assertIn('Replace local',d.text.get('1.0','end'))
        d.confirm.invoke()
        self.drain(d,'receipt')
        self.assertEqual(h.context()['config'],dict(instructions='Keep this',references=[ref('Checklist','x'*2048+'!')]))
        self.assertFalse(self.runtime.calls)

    def test_copy_keeps_unsaved_context_draft_and_frozen_composer_text(self):
        self.seed()
        self.b.choose(self.dest)
        self.editor.load()
        self.b.drain()
        self.editor.instructions.insert('end','My unsaved text')
        self.update()
        self.editor.review()
        d=self.details()
        d.include_item()
        d.review_copy()
        self.drain(d,'review')
        before=len(self.b.client.calls)
        d.commit();d.commit()
        self.assertIsNotNone(d.attempt())
        self.drain(d,'receipt')
        self.assertEqual(len(self.b.client.calls),before+1)
        self.assertFalse(d.attempt())
        self.assertIsNone(self.editor.view()['base'])
        self.assertEqual(self.editor.instructions.get('1.0','end-1c'),'My unsaved text')
        self.assertFalse(self.runtime.calls)
        self.assertFalse(self.app.composer.use_context.get())

    def test_lost_copy_reply_can_only_be_inspected_after_refresh(self):
        d=self.copy_review()
        d.commit()
        self.b.client.result={'terminal':False}
        self.drain(d)
        self.assertTrue(d.retired)
        self.assertTrue(self.editor.project_copy_pending())
        d.destroy()
        self.b.load()
        d=self.open(self.dest)
        self.assertIn('disabled',d.refresh.state())
        self.assertIn('disabled',self.editor.copy_button.state())
        self.assertIsNone(self.editor.open_copy())
        self.editor.review();self.editor.save()
        self.assertIsNone(self.app.pending)
        d.inspect_button.invoke()
        self.drain(d,'receipt')
        self.assertFalse(self.editor.project_copy_pending())
        self.assertEqual(sum(r['action']=='apply_project_copy' for r in self.b.client.calls),1)
        self.assertEqual(self.editor.view()['project_receipt']['revision'],1)

    def test_wrong_publisher_receipt_leaves_original_identity_for_inspection(self):
        d,e=self.draft()
        e.review_button.invoke()
        self.drain(d,'review')
        d.commit()
        self.b.client.result['memory_command_results'][0]['readback']['receipt']['version']='0'*64
        self.drain(d)
        self.assertTrue(d.retired)
        self.b.load()
        d=self.open(self.a)
        self.assertIn('disabled',d.new_button.state())
        d.inspect()
        self.drain(d,'receipt')
        self.assertEqual(sum(r['action']=='save_project_shelf' for r in self.b.client.calls),1)

    def test_switch_during_save_attaches_receipt_only_to_original_chat(self):
        d=self.copy_review()
        d.commit()
        key=self.editor.key
        d.destroy()
        self.b.choose(self.a)
        self.b.drain()
        self.assertFalse(self.editor.view().get('project_receipt'))
        self.assertTrue(self.editor.view(key)['project_receipt']['receipt'])
        self.assertFalse(self.editor.view(key).get('project_attempt'))

    def test_stale_source_refuses_save_no_automatic_rerun(self):
        d=self.copy_review()
        self.put(self.source,'new',[ref('Latest','changed')],key='changed')
        d.commit()
        self.drain(d)
        self.assertTrue(d.retired)
        self.b.load()
        d=self.open(self.dest)
        d.inspect()
        self.drain(d,'receipt')
        self.assertIn('No save',d.status.get())
        d.refresh.invoke()
        self.drain(d,'index')
        d.open_button.invoke()
        self.drain(d,'detail')
        self.assertIn('changed',d.info.cget('text'))
        self.assertIn('disabled',d.read_button.state())
        self.assertIn('disabled',d.include_button.state())
        self.assertFalse(list((self.runtime.catalog.root/self.dest/'history').iterdir()))

    def test_older_controller_and_managed_child_do_not_offer_projects(self):
        owner=self.app.owner
        capabilities=owner['capabilities']
        owner['capabilities']=[key for key in capabilities if key!='project_shelves']
        self.editor.controls()
        self.assertIsNone(self.editor.open_projects())
        self.assertIn('disabled',self.editor.project_button.state())
        owner['capabilities']=capabilities
        self.app.rows[self.a]['managed_reviewer']=True
        self.editor.controls()
        self.assertIn('disabled',self.editor.project_button.state())
        self.assertIsNone(self.editor.open_projects())

    def test_change_chat_while_loading_cannot_retarget_a_shelf(self):
        self.seed()
        d=self.open()
        d.refresh.invoke()
        self.b.choose(self.dest)
        self.drain(d)
        self.assertTrue(d.retired)
        self.assertIsNone(d.listing)
        self.assertFalse(d.body.winfo_manager())
        self.assertFalse(self.runtime.calls)

    def test_keyboard_disclosure_and_visible_controls_at_narrow_size(self):
        self.seed()
        self.root.attributes('-alpha',0.0)
        self.root.geometry('860x630+25000+25000')
        self.root.deiconify()
        self.app.tabs.select(self.editor)
        d=self.open(self.dest)
        d.attributes('-alpha',0.0)
        d.geometry('400x450+25000+25000')
        d.deiconify()
        self.update()
        def reveal(*widgets):
            for widget in widgets:
                self.assertTrue(widget.winfo_ismapped(),str(widget))
                widget.focus_force()
                self.update()
                self.assertGreaterEqual(widget.winfo_rootx(),d.winfo_rootx()-1)
                self.assertLessEqual(widget.winfo_rootx()+widget.winfo_width(),
                                     d.winfo_rootx()+d.winfo_width()+1,str(widget))
                top=d.viewport.canvas.winfo_rooty()
                self.assertGreaterEqual(widget.winfo_rooty(),top-1,str(widget))
                self.assertLessEqual(widget.winfo_rooty()+widget.winfo_height(),
                                     top+d.viewport.canvas.winfo_height()+1,str(widget))
        reveal(d.refresh,d.new_button)
        d.refresh.invoke()
        self.drain(d)
        d.shelves.focus_force()
        self.update()
        d.shelves.event_generate('<Return>')
        self.drain(d,'detail')
        d.tree_items.focus_force()
        self.update()
        d.tree_items.event_generate('<space>')
        self.update()
        self.assertEqual(d.chosen,{0:False})
        reveal(d.read_button,d.include_button,d.review_button)
        d.tree_items.focus_force()
        self.update()
        d.tree_items.event_generate('<Return>')
        self.drain(d,'read')
        self.assertGreater(d.text.winfo_height(),60)
        reveal(d.back,d.more)
        d.back.invoke()
        self.update()
        d.review_button.invoke()
        self.drain(d,'review')
        reveal(d.back,d.confirm)
        d.confirm.event_generate('<Escape>')
        self.update()
        self.assertTrue(d.closed)
        self.assertFalse(list((self.runtime.catalog.root/self.dest/'history').iterdir()))

    def test_new_members_can_supply_material_and_cannot_leave_with_hidden_pins(self):
        extra=self.runtime.catalog.open_history(self.dest)
        self.put(extra,'Local only',[ref('Contribution','Agreed')])
        d,e=self.draft()
        e.add_button.invoke()
        e.combo.current(1)
        e.combo.event_generate('<<ComboboxSelected>>')
        self.update()
        self.assertFalse(e.refs.get_children())
        e.load_button.invoke()
        self.drain(d,'sources')
        e.pin_button.invoke()
        e.done_button.invoke()
        self.update()
        self.assertEqual(len(e.pins),2)
        e.members_button.invoke()
        self.update()
        e.toggle_button.invoke()
        self.assertIn('Remove references',d.status.get())
        self.assertEqual(e.members,[self.dest])
        e.done_button.invoke()
        self.update()
        d.select(e.tree,1)
        self.update()
        e.remove_button.invoke()
        self.update()
        e.members_button.invoke()
        self.update()
        e.toggle_button.invoke()
        self.assertEqual(e.members,[])
        e.done_button.invoke()
        self.update()
        e.discard_button.invoke()
        self.assertFalse(self.runtime.catalog._projects)

    def test_badly_correlated_copy_reply_does_not_clear_outstanding_save(self):
        d=self.copy_review()
        d.commit()
        self.b.client.result['memory_command_results'][0]['readback']['changes'][0]['target_index']=4
        self.drain(d)
        self.assertTrue(d.retired)
        self.assertTrue(d.attempt())
        self.assertFalse(self.editor.view().get('project_receipt'))
        self.assertEqual(self.runtime.catalog.open_history(self.dest).context()['revision'],1)

    def test_hidden_or_unexpected_members_cannot_enter_a_displayed_receipt(self):
        self.seed()
        d=self.open(self.dest)
        d.refresh.invoke()
        self.drain(d)
        d.open_button.invoke()
        page=self.b.client.result['memory_command_results'][0]['readback']
        page['titles']['chat-'+'f'*32]='outside'
        self.drain(d)
        self.assertTrue(d.retired)
        self.assertIsNone(d.detail)

    def test_changed_review_after_back_cannot_confirm_previous_copy(self):
        d=self.copy_review()
        self.assertIsNotNone(d.review)
        d.back.invoke()
        self.update()
        self.assertIsNone(d.review)
        d.include_button.invoke()
        self.assertEqual(d.chosen,{})
        d.commit()
        self.assertIsNone(self.app.pending)
        self.assertFalse(list((self.runtime.catalog.root/self.dest/'history').iterdir()))

    def test_local_draft_rejects_blank_name_and_text_without_a_pin(self):
        d=self.open()
        d.new_button.invoke()
        e=d.draft
        e.review_button.invoke()
        self.assertIn('shelf name',d.status.get().lower())
        e.name.set('project')
        e.review_button.invoke()
        self.assertIn('one saved text',d.status.get())
        self.assertEqual(d.stage,'draft')
        self.assertFalse(self.app.pending)

    def test_changed_source_still_allows_deliberate_revoke(self):
        self.seed()
        self.put(self.source,'no refs',[],key='later')
        d=self.details(self.a)
        self.assertIn('disabled',d.read_button.state())
        d.withdraw_button.invoke()
        self.drain(d,'review')
        d.back.invoke()
        self.update()
        self.assertEqual(d.stage,'draft')
        d.draft.discard_button.invoke()
        self.update()
        self.assertEqual(d.stage,'detail')
        self.assertEqual(self.runtime.catalog._project_writes,1)
