"""Reading position during exported-timestamp refreshes; no runtime/provider/input."""
import copy
import tkinter as tk
import unittest

from aurora_navigation_context import DEFAULT_CONFIG
from aurora_navigation_inclusion_panel import NavigationInclusionDialog


def inclusion_fixture(root):
    root.state_cache=dict(timestamp='2026-11-11T12:00:00Z',modes=dict(context_navigation=DEFAULT_CONFIG))
    root.settings_transaction_pending=None
    root._get_control_panel_settings_snapshot=lambda **kw:(_ for _ in ()).throw(ValueError('Synthetic inspection only; no transaction is submitted.'))
    parent=tk.Toplevel(root);parent.withdraw();parent.browser=object()
    parent.owner_app=lambda _browser:root;parent.signature=lambda:('fixed synthetic selection',)
    parent.result=dict(coverage=dict(selected=60,included=1,omitted=59,
        omissions=[dict(source_id='synthetic-source-'+str(n),reason='Outside this bounded metadata preview') for n in range(59)]))
    dialog=NavigationInclusionDialog(parent)
    return parent,dialog


class InclusionRefreshTests(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk();self.root.withdraw();self.addCleanup(self.root.destroy)
        from aurora2_control_panel import AuroraControlPanel
        AuroraControlPanel._build_styles(self.root)
        self.parent,self.dialog=inclusion_fixture(self.root)
        self.dialog.attributes('-alpha',0);self.dialog.geometry('600x500');self.root.update()
        self.addCleanup(self.dialog.destroy)

    def test_timestamp_refresh_keeps_scroll_and_unchanged_selection(self):
        d=self.dialog;t=d.detail.text;t.yview_moveto(.5);t.tag_add('sel','35.0','35.12');self.root.update()
        position=(t.index('@0,0'),t.bbox('@0,0')[1]);selection=t.get('sel.first','sel.last');d.focus_force();t.focus_force();self.root.update()
        self.root.state_cache['timestamp']='2026-11-11T12:00:01Z';d.refresh();self.root.update()
        self.assertEqual((t.index('@0,0'),t.bbox('@0,0')[1]),position)
        self.assertEqual(t.get('sel.first','sel.last'),selection)
        self.assertIn('2026-11-11T12:00:01Z',t.get('1.0','end'))
        self.assertIs(self.root.focus_get(),t);self.assertEqual(str(t['state']),'disabled')

    def test_changed_selected_timestamp_is_not_retained_as_stale_selection(self):
        d=self.dialog;t=d.detail.text;t.tag_add('sel','2.0','2.end')
        self.root.state_cache['timestamp']='2026-11-11T12:00:59Z';d.refresh();self.root.update()
        self.assertFalse(t.tag_ranges('sel'));self.assertIn('12:00:59Z',t.get('1.0','end'))

    def test_narrow_wrapped_view_survives_repeated_timestamp_updates(self):
        d=self.dialog;d.geometry('480x420');self.root.update();t=d.detail.text
        t.yview_scroll(25,'units');self.root.update()
        position=(t.index('@0,0'),t.bbox('@0,0')[1])
        self.assertNotEqual(position[0],'1.0')
        for i in range(8):
            self.root.state_cache['timestamp']=f'Synthetic export {i:03d}';d.refresh();self.root.update()
            self.assertEqual((t.index('@0,0'),t.bbox('@0,0')[1]),position)

    def test_meaningful_evidence_change_still_uses_normal_reset(self):
        d=self.dialog;t=d.detail.text;t.yview_moveto(.8);t.tag_add('sel','35.0','35.10')
        self.root.state_cache['modes']['context_navigation']='{"mode":"off"}'
        d.receipt=dict(error='synthetic uncertain acknowledgement');d.refresh();self.root.update()
        self.assertLess(t.yview()[0],.05);self.assertFalse(t.tag_ranges('sel'))
        self.assertIn('uncertain acknowledgement',t.get('1.0','end'))

    def test_raw_json_timestamp_refresh_retains_read_position_and_receipts(self):
        d=self.dialog;d.detail.mode.set('Raw JSON');d.detail.render();t=d.detail.text;t.yview_moveto(.55);self.root.update()
        position=(t.index('@0,0'),t.bbox('@0,0')[1]);receipt=copy.deepcopy(d.receipt)
        self.root.state_cache['timestamp']='2026-11-11T12:00:02Z';d.refresh();self.root.update()
        self.assertEqual((t.index('@0,0'),t.bbox('@0,0')[1]),position);self.assertEqual(d.receipt,receipt)
        self.assertIsNone(d.pending);self.assertIsNone(d.prepared)


if __name__=='__main__':unittest.main()
