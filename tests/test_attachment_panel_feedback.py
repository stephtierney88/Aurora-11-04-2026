"""Synthetic receipt presentation and bounded-form regression checks; no runtime I/O."""
import json
import copy
from pathlib import Path
import sys
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch
from types import MethodType, SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from aurora_attachment_panel import AttachmentDialog
from aurora_summary_panel import SummaryPanel


class AttachmentFeedbackTests(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk();self.root.withdraw()
        self.panel=ttk.Frame(self.root);self.panel.app=self.root
        self.record=dict(id='a'*32,label='Readable source name',characters=101,description='Long description. '*27)
        self.panel.state=lambda:dict(records=[self.record]);self.panel.pending_request=None
        self.panel.status=tk.StringVar(master=self.root)
        self.panel.run=lambda *_a,**_k:self.fail('Presentation check must not submit a command')
        show=tk.Toplevel.deiconify
        with patch.object(tk.Toplevel,'deiconify',lambda w:(w.attributes('-alpha',0),show(w))[-1]):
            self.window=AttachmentDialog(self.panel,self.record['id'])
        self.root.update()

    def tearDown(self):
        self.window.destroy();self.root.destroy()

    def receipt(self,status='processed',terminal=True):
        self.window.pending='fixture-request';self.window.operation='preview_attachment'
        return dict(request_id='fixture-request',status=status,terminal=terminal,reason='Envelope evidence',
            history_command_results=[dict(command='CONTEXT_SOURCE',success=True,effect_status='observed',text='Synthetic preview',
                attachment_preview=dict(selector=dict(source_id=self.record['id'],mode='excerpt',destination='pinned'),
                    selected_characters=1190,preview_text_omitted=0,can_apply=True,attached_characters_before=0,
                    attached_characters_after=1190,accounting_before=dict(text_estimate=0),accounting_after=dict(text_estimate=300)))])

    def test_read_handoff_keeps_label_and_exact_identity(self):
        evidence=dict(location='synthetic',version='b'*64,source_digest='c'*64,content_sha256='d'*64,start=0,end=101)
        self.window.use_read_options(dict(source_id=self.record['id'],mode='excerpt',destination='pinned',offset=0,length=101,read_evidence=evidence))
        self.assertIn(self.record['label'],self.window.source_id.get())
        self.assertEqual(self.window.options()['source_id'],self.record['id'])
        self.assertEqual(str(self.window.source_box['state']),'disabled')

    def test_short_description_retains_full_details(self):
        self.assertIn('full description',self.window.source_info.get())
        self.assertIn(self.record['description'],self.window.source_details.get('1.0','end'))
        self.assertIn(self.record['id'],self.window.source_details.get('1.0','end'))

    def test_preview_labels_projected_size_and_retains_envelope(self):
        self.window.receive_receipt(self.receipt())
        self.assertIn('1190 model-text characters (including reference text)',self.window.text.get('1.0','end'))
        evidence=json.loads(self.window.evidence.get('1.0','end'))
        self.assertEqual(evidence['receipt_status'],'processed');self.assertTrue(evidence['receipt_terminal'])
        self.assertEqual(evidence['receipt_reason'],'Envelope evidence')
        self.assertIsNone(self.window.pending);self.assertIsNotNone(self.window.preview_result)

    def test_uncertain_success_payload_cannot_enable_replay(self):
        result=self.receipt('uncertain',False);self.window.operation='apply_attachment'
        self.window.receive_receipt(result)
        self.assertEqual(self.window.pending,'fixture-request');self.assertIsNone(self.window.preview_result)
        self.assertIn('Outcome unconfirmed',self.window.text.get('1.0','end'))
        self.assertNotIn('attached successfully',self.window.text.get('1.0','end'))
        self.assertEqual(str(self.window.apply_button['state']),'disabled')
        self.assertEqual(str(self.window.preview_button['state']),'disabled')
        self.window.apply();self.window.preview() # must not call panel.run
        result.update(status='processed',terminal=True)
        self.window.receive_receipt(result)
        self.assertIsNone(self.window.pending)
        self.assertIn('applied successfully',self.window.text.get('1.0','end'))

    def test_duplicate_uncertain_retains_identity(self):
        self.window.receive_receipt(self.receipt('duplicate_uncertain',True))
        self.assertEqual(self.window.pending,'fixture-request');self.assertIsNone(self.window.preview_result)

    def test_foreign_receipt_does_not_replace_feedback(self):
        result=self.receipt();result['request_id']='foreign';before=self.window.status.get()
        self.window.receive_receipt(result)
        self.assertEqual(self.window.status.get(),before);self.assertEqual(self.window.pending,'fixture-request')

    def navigation_fixture(self,workspace=True):
        self.routes=[];self.revealed=[]
        self.root.show_tab=lambda name:(self.routes.append(name) or True)
        self.root.page_views={name:SimpleNamespace(inner=self.panel,canvas=SimpleNamespace(yview_moveto=self.revealed.append))
                              for name in ('Context','The Switchboard','Dashboard')}
        self.panel.workspace_mode=workspace
        self.panel.board=SimpleNamespace(jump=lambda section:self.routes.append('legacy section'))
        self.panel.tree=ttk.Treeview(self.panel);self.panel.tree.insert('','end',iid=self.record['id'])
        self.panel.show_details=lambda:None
        self.root.dashboard_events_tree=ttk.Treeview(self.root)
        self.root.dashboard_events_tree.insert('','end',iid='foreign')
        self.root.dashboard_events_tree.insert('','end',iid='exact')
        self.root._dashboard_events_by_iid={'foreign':dict(request_id='other'),'exact':dict(request_id='fixture-request')}
        self.root._show_dashboard_receipt=lambda:None
        self.root.attributes('-alpha',0)
        self.panel.inspect_attachment=MethodType(SummaryPanel.inspect_attachment,self.panel)

    def test_uncertain_inspection_retains_frozen_draft_and_pending_id(self):
        self.navigation_fixture()
        evidence=dict(location='synthetic',version='b'*64,source_digest='c'*64,content_sha256='d'*64,start=0,end=101)
        self.window.use_read_options(dict(source_id=self.record['id'],mode='excerpt',destination='pinned',offset=0,length=101,read_evidence=evidence))
        before=copy.deepcopy(self.window.options())
        self.window.receive_receipt(self.receipt('uncertain',False))
        receipt=self.window.evidence.get('1.0','end')
        self.window.activity_button.invoke();self.window.sources_button.invoke()
        self.assertEqual(self.routes,['Dashboard','Context'])
        self.assertEqual(self.root.dashboard_events_tree.selection(),('exact',))
        self.assertEqual(self.panel.tree.selection(),(self.record['id'],))
        self.assertEqual(self.window.options(),before);self.assertEqual(self.window.pending,'fixture-request')
        self.assertEqual(self.window.evidence.get('1.0','end'),receipt)
        self.assertTrue(self.window.apply_button.instate(['disabled']))
        self.assertTrue(self.window.preview_button.instate(['disabled']))
        self.assertIn('no retry or read',self.window.status.get())

    def test_settled_receipt_still_navigates_to_exact_activity(self):
        self.navigation_fixture();self.window.receive_receipt(self.receipt())
        self.window.activity_button.invoke()
        self.assertIsNone(self.window.pending);self.assertEqual(self.window.receipt_id,'fixture-request')
        self.assertEqual(self.root.dashboard_events_tree.selection(),('exact',))

    def test_missing_receipt_does_not_select_an_unrelated_row(self):
        self.navigation_fixture();self.root.dashboard_events_tree.selection_set('foreign')
        self.window.receipt_id='missing';self.window.activity_button.invoke()
        self.assertEqual(self.root.dashboard_events_tree.selection(),())
        self.assertIn('not in the displayed Activity',self.window.status.get())

    def test_legacy_sources_and_missing_source_preserve_draft(self):
        self.navigation_fixture(False);self.panel.tree.delete(self.record['id'])
        before=self.window.options();self.window.sources_button.invoke()
        self.assertEqual(self.routes,['The Switchboard','legacy section'])
        self.assertIn('absent from the displayed choices',self.window.status.get())
        self.assertEqual(before,self.window.options())

    def test_failed_navigation_preserves_uncertainty(self):
        self.navigation_fixture();self.root.show_tab=lambda name:False
        self.window.receive_receipt(self.receipt('uncertain',False));self.window.activity_button.invoke()
        self.assertIn('Inspection unavailable',self.window.status.get())
        self.assertEqual(self.window.pending,'fixture-request')
        self.assertTrue(self.window.apply_button.instate(['disabled']))

    def test_readonly_text_allows_keyboard_exit(self):
        for widget in (self.window.text,self.window.evidence,self.window.source_details):
            self.assertEqual(self.window.advance_focus(widget,False),'break')
            self.assertEqual(self.window.advance_focus(widget,True),'break')

    def test_narrow_form_reveals_controls_and_keeps_draft(self):
        before=self.window.options()
        for size in ('360x360','520x480','900x670'):
            self.window.geometry(size)
            for _ in range(6):self.root.update()
            vp=self.window.viewport
            self.assertLessEqual(vp.inner.winfo_width(),vp.canvas.winfo_width()+3)
            for widget in (self.window.preview_button,self.window.text,self.window.source_box,self.window.activity_button,self.window.sources_button):
                vp.reveal(widget)
                for _ in range(3):self.root.update()
                top=widget.winfo_rooty()-vp.canvas.winfo_rooty()
                self.assertLess(top,vp.canvas.winfo_height())
                self.assertGreater(top+widget.winfo_height(),0)
            self.assertEqual(before,self.window.options())


if __name__=='__main__':unittest.main()
