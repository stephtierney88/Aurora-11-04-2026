"""Headless controller tests; native geometry/painting remain a separate acceptance pass."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from aurora_reference_panel import ReferenceTreeViewer
from aurora_summary_panel import SummaryPanel


class Value:
    def __init__(self, value=''):self.value=value
    def get(self):return self.value
    def set(self,value):self.value=value


class Tree:
    def __init__(self):self.rows={}; self.selected=[]
    def get_children(self):return list(self.rows)
    def delete(self,*keys):
        for key in keys:self.rows.pop(key,None)
    def insert(self,parent,_end,iid,**kwargs):self.rows[iid]=dict(parent=parent,**kwargs)
    def selection(self):return self.selected
    def selection_set(self,key):self.selected=[key]
    def focus(self,key):pass
    def see(self,key):pass
    def item(self,key,**kwargs):self.rows[key].update(kwargs)


class ReferenceViewerTests(unittest.TestCase):
    def viewer(self):
        viewer=object.__new__(ReferenceTreeViewer)
        viewer.window=SimpleNamespace(winfo_exists=lambda:True)
        viewer.request='request-1'; viewer.graph=None; viewer.nodes={}; viewer.rows={}
        viewer.status=Value(); viewer.tree=Tree(); viewer.details=Mock(); viewer.query=Value()
        viewer.panel=SimpleNamespace(open_id=Mock(),clipboard_clear=Mock(),clipboard_append=Mock(),run=Mock())
        return viewer

    def graph(self):
        return dict(roots=['a'],version='v1',options={'source_ids':['a']},scope='bounded',
            nodes=[dict(id='a',source_id='a',label='Library',target='aurora-context://a',status='verified record',destination='reference'),
                   dict(id='b',source_id='',label='External',target='C:/do-not-open.txt',status='external; not opened')],
            edges=[dict(parent='a',child='b',relation='reference',label='External')],
            coverage=dict(complete=True,depth_boundaries=0,dropped_edges=0,roots_omitted=0,issue_count=0))

    def deliver(self,viewer):
        viewer.receive_receipt({'request_id':'request-1'},[dict(success=True,reference_graph=self.graph())])

    def test_receipt_identity_and_error_keep_previous_snapshot(self):
        viewer=self.viewer()
        viewer.receive_receipt({'request_id':'wrong'},[dict(success=True,reference_graph=self.graph())])
        self.assertIsNone(viewer.graph)
        self.deliver(viewer)
        self.assertEqual(len(viewer.tree.rows),2)
        self.assertIsNone(viewer.request)
        viewer.request='error'
        viewer.receive_receipt({'request_id':'error'},[])
        self.assertEqual(viewer.graph['version'],'v1')
        self.assertIn('Prior snapshot remains',viewer.status.get())

    def test_external_open_is_blocked_copy_is_exact(self):
        viewer=self.viewer(); self.deliver(viewer)
        viewer.tree.selection_set('row-1'); viewer.open_source(); viewer.copy_reference()
        viewer.panel.open_id.assert_not_called()
        viewer.panel.clipboard_append.assert_called_once_with('C:/do-not-open.txt')
        viewer.tree.selection_set('row-0'); viewer.open_source()
        viewer.panel.open_id.assert_called_once_with('a')

    def test_refresh_is_explicit_and_closed_view_ignores_updates(self):
        viewer=self.viewer(); self.deliver(viewer)
        viewer.observe_version('v2')
        self.assertIn('older tree snapshot',viewer.status.get())
        viewer.panel.run.assert_not_called()
        viewer.window.winfo_exists=lambda:False
        viewer.request='request-1'; viewer.graph=None
        self.deliver(viewer)
        self.assertIsNone(viewer.graph)

    def test_repeat_load_is_not_submitted_while_waiting(self):
        viewer=self.viewer(); viewer.submit([])
        viewer.panel.run.assert_not_called()
        self.assertIn('No duplicate',viewer.status.get())

    def test_find_and_search_branch_do_not_open_body(self):
        viewer=self.viewer(); self.deliver(viewer)
        viewer.query.set('library'); viewer.find_next()
        self.assertEqual(viewer.tree.selection(),['row-0'])
        window=SimpleNamespace(search_scope=Value(),search_summary=Value())
        viewer.panel.search_dialog=lambda:window
        viewer.search_branch()
        self.assertEqual(window.search_root_ids,['a'])
        self.assertEqual(window.search_scope.get(),'references')
        viewer.panel.open_id.assert_not_called()

    def test_summary_routes_exact_viewer_receipts_even_after_other_request(self):
        viewer=Mock()
        panel=SimpleNamespace(reference_viewer=viewer,pending_request='newer')
        result={'request_id':'older','history_command_results':[]}
        SummaryPanel.receive_receipt(panel,result)
        viewer.receive_receipt.assert_called_once_with(result,[])


if __name__=='__main__':unittest.main()
