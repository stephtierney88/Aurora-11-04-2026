"""Exact field navigation and detached popout selection; synthetic sources only."""
import ast
from copy import deepcopy
import gc
import json
from pathlib import Path
from types import SimpleNamespace as NS
import tkinter as tk
import sys
import unittest

from aurora_conversation import build_conversation_snapshot
from aurora_conversation_card_panel import ConversationCardInspector
from aurora_conversation_card_read import CardFieldRead,CardFieldReader,read_command
from aurora_conversation_delivery import ConversationPopout
import aurora_message_card_reads as reads
from tests import test_conversation_cards as fixtures
from tests.test_conversation_card_gui import CardGUIFixture


def enable_reads(core):
    previous=core.send
    core.fixture.rt.COMMAND_READBACKS=NS(record_chars=8192)
    def send(command):
        if not command.startswith('READ_MESSAGE_CARD('):return previous(command)
        core.sent.append(command)
        result=reads.execute(core.fixture.rt,command[len('READ_MESSAGE_CARD('):-1].split(','),True)
        request='read-'+str(len(core.sent));core.receipts[request]=dict(terminal=True,history_command_results=[result])
        return dict(request_id=request,client_id='fixture')
    core.send=send


class ExactCardReadTests(unittest.TestCase):
    def setUp(self):
        self.core=fixtures.CardPreferenceTests('test_real_shared_freeze_publish_and_original_preservation');self.core.setUp()
        self.addCleanup(self.core.doCleanups);enable_reads(self.core)
        self.core.fixture.rows[0]['summary']='Chunk 😀 '*400
        self.row=build_conversation_snapshot({'history_store':self.core.fixture.rows})['retained']['rows'][0]

    def job(self,**kw):
        return CardFieldRead(self.row,'summary',root=self.core.fixture.root,send=self.core.send,
            receipt_reader=lambda root,request,**args:self.core.receipts[request],clock=lambda:self.core.now,**kw)

    def test_exact_unicode_pages_preserve_source_and_never_prefetch(self):
        before=deepcopy(self.core.fixture.rows);job=self.job(limit=128);job.start();job.start();job.poll();job.poll()
        self.assertEqual(len(self.core.sent),1);self.assertEqual(job.page['coverage']['next_offset'],128)
        self.assertEqual(job.page['value'],before[0]['summary'][:128])
        second=self.job(offset=128,limit=128);second.start();second.poll()
        self.assertEqual(second.page['value'],before[0]['summary'][128:256]);self.assertEqual(self.core.fixture.rows,before)

    def test_stale_source_and_bad_identity_do_not_fall_back(self):
        self.core.fixture.rows[0]['summary']='changed';job=self.job();job.start();job.poll()
        self.assertIsNone(job.page);self.assertIn('changed',job.status);self.assertEqual(len(self.core.sent),1)

    def test_historical_missing_revision_and_invalid_bounds_reject_before_send(self):
        for changes in (dict(retained=False),dict(historical_revision=True),dict(event={"kind":"old"}),dict(card={})):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                read_command(dict(self.row,**changes),'summary')
        for offset,limit in ((-1,512),(0,0),(0,2049)):
            with self.assertRaises(ValueError):self.job(offset=offset,limit=limit)
        self.assertEqual(self.core.sent,[])

    def test_missing_field_is_explicit(self):
        self.core.fixture.rows[0].pop('summary')
        self.row=build_conversation_snapshot({'history_store':self.core.fixture.rows})['retained']['rows'][0]
        job=self.job();job.start();job.poll()
        self.assertEqual(job.page['field_status'],'missing');self.assertIsNone(job.page['coverage'])

    def test_capacity_error_requires_explicit_smaller_page(self):
        job=self.job(limit=2048);job.start();job.poll()
        self.assertIsNone(job.page);self.assertIn('capacity',job.status)
        small=self.job(limit=128);small.start();small.poll();self.assertIsNotNone(small.page)

    def test_wrong_revision_field_range_or_duplicate_result_reject(self):
        for change in ('revision','field','range','duplicate','value'):
            with self.subTest(change=change):
                job=self.job(limit=128);job.start();receipt=self.core.receipts[job.request['request_id']]
                page=receipt['history_command_results'][0]['readback']
                if change=='revision':page['revision']='0'*64
                elif change=='field':page['field']='original'
                elif change=='range':page['coverage']['omitted_before']=999
                elif change=='value':page['value']='unexpected short'
                else:receipt['history_command_results']*=2
                job.poll();self.assertIsNone(job.page);self.assertTrue(job.done)

    def test_timeout_and_cancel_ignore_late_results(self):
        for cancel in (True,False):
            job=self.job(limit=128);job.start();key=job.request['request_id'];late=self.core.receipts[key]
            self.core.receipts[key]=dict(terminal=False)
            if cancel:job.cancel()
            else:self.core.now+=21;job.poll()
            self.core.receipts[key]=late;job.poll();self.assertIsNone(job.page);self.assertTrue(job.done)

    def test_structured_read_never_opens_reference_targets(self):
        self.core.fixture.rows[0]['files']=[dict(label='missing',reference=dict(uri='file:///not-opened',revision=None,availability='missing'),roles=['referenced'],evidence='claimed')]
        row=build_conversation_snapshot({'history_store':self.core.fixture.rows})['retained']['rows'][0]
        job=CardFieldRead(row,'files',limit=1,root=self.core.fixture.root,send=self.core.send,
            receipt_reader=lambda root,request,**kw:self.core.receipts[request])
        job.start();job.poll();self.assertEqual(job.page['external_targets_opened'],0)
        self.assertEqual(job.page['value'][0]['reference']['availability'],'missing')


class CardNavigationGUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tree=ast.parse(Path('aurora2_control_panel.py').read_text(encoding='utf-8-sig'))
        method=next(n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name=='inspect_conversation_card')
        cls.inspect_method=method

    def setUp(self):
        self.fixture=CardGUIFixture();enable_reads(self.fixture.core)
        self.addCleanup(self.close_fixture)
        f=self.fixture;app=f.root;nav=f.nav
        original=f.core.fixture.rows[0]
        f.core.fixture.rows.extend([dict(deepcopy(original),message_id='second',summary='Second summary',content=dict(type='text',text='Second\nmessage')),
                                   dict(deepcopy(original),message_id='third',summary='Third summary',content=dict(type='text',text='Third'))])
        f.refresh();app.conversation_navigator=nav;app.conversation_text=nav.text
        app.conversation_mode_var=nav.mode;app.conversation_status_var=tk.StringVar(app,value='fixture')
        app.conversation_activity_var=tk.StringVar(app,value='paused');app.conversation_delivery_var=tk.StringVar(app,value='fixture')
        app.ui_preferences={};app.conversation_outbox=NS(awaiting_rows=lambda:[],revision=0)
        app.open_conversation_outbox=lambda:None;app.toggle_chat_head_request=lambda:None
        app.send_raw=f.core.send;app.send_conversation_message=lambda *a,**k:None
        app.refresh_conversation_feedback=lambda:None
        scope=dict(ConversationCardInspector=lambda *a,**kw:ConversationCardInspector(*a,**kw,
                   receipt_reader=lambda root,request,**args:f.core.receipts[request]),ROOT=f.core.fixture.root)
        exec(compile(ast.Module(body=[self.inspect_method],type_ignores=[]),'<guarded-main-card-action>','exec'),scope)
        app.inspect_conversation_card=lambda:scope['inspect_conversation_card'](app)
        self.popout=ConversationPopout(app);self.popout.refresh(nav.text.get('1.0','end-1c'));app.update()

    def close_fixture(self):
        self.fixture.close();self.fixture=None;self.popout=None;gc.collect()

    def test_popout_uses_its_snapshot_not_new_main_line_positions(self):
        f=self.fixture;old_index=self.popout.card_ranges['second'][0]
        f.nav.query.set('Third');f.refresh()
        self.assertFalse(self.popout.select_card_index(old_index))
        self.assertIsNone(f.nav.selected_message_id)
        self.popout.inspect_card();self.assertIsNone(getattr(f.root,'conversation_card_window',None))

    def test_popout_click_opens_exact_original_source_and_main_action(self):
        self.assertTrue(self.popout.select_card_index(self.popout.card_ranges['second'][0]))
        self.popout.inspect_card();panel=self.fixture.root.conversation_card_window
        self.assertEqual(panel.row['message_id'],'second');self.assertEqual(panel.row['text'],'Second\nmessage')
        self.assertEqual(self.fixture.core.sent,[])

    def test_changed_metadata_invalidates_old_selection_even_if_text_equal(self):
        self.popout.select_card_index(self.popout.card_ranges['second'][0])
        self.fixture.core.fixture.rows[1]['summary']='new summary'
        self.fixture.refresh();self.popout.inspect_card()
        self.assertIsNone(self.fixture.nav.selected_message_id)
        self.popout.refresh(self.fixture.nav.text.get('1.0','end-1c'))
        self.assertIsNone(self.popout.card_selected)

    def test_keyboard_selection_and_compact_refresh_preserve_identity(self):
        f=self.fixture;nav=f.nav;nav.card_view.set('Summary');f.refresh()
        self.popout.refresh(nav.text.get('1.0','end-1c'))
        self.popout.text.mark_set('insert',self.popout.card_ranges['third'][0])
        self.popout.select_card_keyboard(NS(keysym='Down'));self.popout.inspect_card()
        self.assertEqual(f.root.conversation_card_window.row['message_id'],'third')
        self.assertEqual(f.root.conversation_card_window.row['text'],'Third')

    def test_bounded_reader_is_explicit_and_next_page_requires_click(self):
        f=self.fixture;f.core.fixture.rows[0]['summary']='A'*1600;f.refresh()
        f.nav.selected_message_id='message-one';panel=f.open();panel.view.set('Summary');panel.render()
        reader=panel.open_field_reader();f.root.update();self.assertEqual(f.core.sent,[])
        reader.read();reader.poll();self.assertEqual(reader.page['coverage']['next_offset'],512)
        self.assertEqual(len(f.core.sent),1);reader.next_page();reader.poll()
        self.assertEqual(reader.page['coverage']['omitted_before'],512);self.assertEqual(len(f.core.sent),2)
        self.assertEqual(f.core.fixture.rows[0]['summary'],'A'*1600)

    def test_reader_missing_field_and_cancel_close_keep_history(self):
        f=self.fixture;f.core.fixture.rows[0].pop('summary');f.refresh();f.nav.selected_message_id='message-one'
        panel=f.open();panel.view.set('Summary');panel.render();reader=panel.open_field_reader()
        reader.read();reader.poll();self.assertIn('missing',reader.text.get('1.0','end'))
        self.assertTrue(reader.next_button.instate(['disabled']))
        self.assertNotIn('summary',f.core.fixture.rows[0])

    def test_reader_cancel_ignores_late_receipt_and_cancels_callback(self):
        f=self.fixture;panel=f.open();reader=panel.open_field_reader()
        reader.reader=lambda *a,**k:dict(terminal=False)
        reader.read();pending=reader._after;reader.cancel();f.root.update()
        self.assertIsNone(reader.page);self.assertNotIn(pending,f.root.tk.call('after','info'))
        reader.destroy();f.root.update()

    def test_long_reference_labels_have_full_detail_and_keyboard_access(self):
        f=self.fixture;row=f.core.fixture.rows[0]
        row['files']=[dict(label='Long reference '+str(i)+' '+('detail '*20),roles=['referenced'],evidence='claimed',
                      reference=dict(uri=f'fixture://missing/{i}',revision=None,availability='missing')) for i in range(24)]
        f.refresh();panel=f.open();panel.geometry('440x540');f.root.update()
        last=str(len(panel.links)-1);panel.references.selection_set(last);panel.references.focus(last)
        panel.expand_reference();self.assertIn('fixture://missing/23',panel.detail.get('1.0','end'))
        self.assertIn('missing',panel.detail.get('1.0','end'));self.assertEqual(f.core.sent,[])

    def test_narrow_field_reader_wraps_controls_and_discloses_capacity(self):
        f=self.fixture;f.core.fixture.rows[0]['summary']='😀'*2048;f.refresh()
        panel=f.open();panel.view.set('Summary');panel.render();reader=panel.open_field_reader()
        reader.geometry('400x510');f.root.update()
        self.assertLess(reader.read_button.winfo_width(),reader.winfo_width())
        reader.limit.set('2048');reader.read();reader.poll()
        self.assertIn('smaller page',reader.text.get('1.0','end'))
        self.assertTrue(reader.next_button.instate(['disabled']))
        reader.limit.set('128');reader.read();reader.poll();self.assertIsNotNone(reader.page)

    def test_reader_field_switch_does_not_reuse_old_page(self):
        panel=self.fixture.open();reader=panel.open_field_reader();reader.read();reader.poll()
        count=len(self.fixture.core.sent);reader.field.set('files');reader.field_changed()
        self.assertIsNone(reader.page);self.assertEqual(len(self.fixture.core.sent),count)
        self.assertEqual(reader.limit.get(),'1');self.assertTrue(reader.next_button.instate(['disabled']))
        self.assertIn('Selected files.',reader.status.get())


if __name__=='__main__':
    if '--fixture' in sys.argv:
        CardNavigationGUITests.setUpClass()
        case=CardNavigationGUITests('test_popout_click_opens_exact_original_source_and_main_action');case.setUp()
        case.fixture.root.title('Aurora Navigation Fixture 258')
        case.fixture.core.fixture.rows[0]['summary']='Exact retained summary. Read pages deliberately; linked files stay references. '*30
        case.fixture.refresh();case.popout.refresh(case.fixture.nav.text.get('1.0','end-1c'))
        Path(sys.argv[-1]).write_text(json.dumps(dict(scratch=str(case.fixture.core.fixture.root))))
        try:case.fixture.root.mainloop()
        finally:case.doCleanups()
    else:unittest.main()
