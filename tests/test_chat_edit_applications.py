"""WE2b Preview/Apply only on owned NTFS fixtures; no live provider/native actions."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

from aurora_chat_catalog import ChatCatalog,ChatCatalogBlocked
from aurora_chat_edit_applications import ChatEditApplications
from aurora_chat_edit_application_history import INTENT,RESULT
from aurora_chat_runtime import prepare_plan
from aurora_chat_workspace_runtime import run_workspace_edit_input
from aurora_direct_files import _WindowsFiles
from aurora_direct_write import _WindowsWriter
from aurora_execution_history import canonical
from aurora_runtime_work import WorkCancelled
from tests import test_chat_workspace_edit_runtime as generation


@unittest.skipUnless(os.name=='nt','Windows NTFS scoped writer')
class EditApplicationTests(unittest.TestCase):
    def setUp(self):
        self.b=generation.EditRuntimeTests();self.b.setUp();self.addCleanup(self.b.doCleanups)
        self.rt=self.b.rt;self.h=self.b.h;self.q=self.b.q;self.chat=self.b.chat;self.catalog=self.b.b.b.c.catalog
        self.clock=[0.0];self.manager=ChatEditApplications(self.rt,self.catalog,clock=lambda:self.clock[0]);self.addCleanup(self.manager.close)
        self.reselect();self.target=self.b.b.b.d.workspace/'input.txt'
    def reselect(self,disk=True):
        self.assertTrue(self.b.b.b.service.close());self.service=self.b.b.b.d.select(disk_only_writes=disk)
        self.b.b.b.service=self.service;self.rt.DIRECT_TOOLS=self.service
    def generate(self,*,request='one',text='new bytes'):
        if request=='one':row=self.b.enqueue()
        else:
            p=self.b.select(self.target.read_bytes());identity=dict(client_id='apply378',request_id=request,message_id=request)
            row=self.q.enqueue('New explicit proposal',identity=identity,plan=prepare_plan(self.rt,self.catalog,self.chat),
                workspace_selection=p['selection'],workspace_edit_selection=p['edit_selection'])['receipt']
        self.b.normal(text);out=self.b.run_one(row);self.reference=out['response'];self.application_id=out['application_id'];return out
    def preview(self,**kw):return self.manager.preview(self.chat,self.reference,editor_policy=kw.pop('editor_policy','disk_only_authorized'),**kw)
    def apply(self,p):return self.manager.apply(p['preview_id'],p['review_sha256'])
    def status(self):return self.manager.status(self.chat,self.reference)
    def test_preview_is_read_only_and_pages_exact_text_without_reservation(self):
        self.generate();before=self.target.read_bytes();count=len(self.service.commands.routes.journal._entries);calls=len(self.b.calls)
        p=self.preview();self.assertTrue(p['application_available']);self.assertEqual(self.target.read_bytes(),before)
        self.assertEqual(len(self.service.commands.routes.journal._entries),count);self.assertEqual(len(self.b.calls),calls)
        page=self.manager.read_preview(p['preview_id'],'before',0,2048);self.assertEqual(page['text'].encode(),before)
        self.assertFalse(page['reread_source']);self.assertIn('+new bytes',self.manager.read_preview(p['preview_id'],'diff',0,2048)['text'])
        self.assertFalse(list(self.target.parent.glob('.aurora-original-*')))
    def test_apply_writes_once_preserves_backup_and_links_receipts(self):
        self.generate();old=self.target.read_bytes();p=self.preview();calls=len(self.b.calls);out=self.apply(p)
        self.assertEqual(out['status'],'applied');self.assertFalse(out['chat_publication_gap']);self.assertEqual(self.target.read_bytes(),b'new bytes')
        self.assertEqual(Path(out['backup']['path']).read_bytes(),old);self.assertEqual(len(self.b.calls),calls);self.assertIsNone(self.service.output)
        with patch.object(_WindowsWriter,'open_target',side_effect=AssertionError('no duplicate write')):
            dup=self.apply(p);self.assertTrue(dup['duplicate_suppressed']);self.assertEqual(dup['status'],'applied')
        self.assertEqual(len(list(self.target.parent.glob('.aurora-original-*'))),1)
    def test_unknown_or_non_effective_editor_choice_never_grants_apply(self):
        self.generate();p=self.preview(editor_policy='unknown');self.assertFalse(p['application_available'])
        self.assertEqual(p['application_reason'],'choose_disk_only_for_this_review')
        with self.assertRaises(ValueError):self.apply(p)
        self.reselect(False);p=self.preview();self.assertFalse(p['application_available'])
        self.assertEqual(p['application_reason'],'effective_direct_disk_only_required')
        with self.assertRaises(ValueError):self.apply(p)
        self.assertEqual(self.status()['status'],'not_attempted')
    def test_expired_discarded_and_wrong_review_never_dispatch(self):
        self.generate();p=self.preview()
        with self.assertRaises(ValueError):self.manager.apply(p['preview_id'],'0'*64)
        self.clock[0]=301
        with self.assertRaises(ValueError):self.apply(p)
        self.clock[0]=0;p=self.preview();self.manager.discard(p['preview_id'])
        with self.assertRaises(ValueError):self.apply(p)
        self.assertEqual(self.status()['status'],'not_attempted')
    def test_history_capacity_is_checked_before_direct_reservation(self):
        self.generate();p=self.preview();count=len(self.h._load()['events'])
        with patch('aurora_chat_history.MAX_EVENTS',count+1),self.assertRaisesRegex(ValueError,'history capacity'):
            self.apply(p)
        self.assertEqual(self.status()['status'],'not_attempted');self.assertFalse(list(self.target.parent.glob('.aurora-original-*')))
    def test_missing_digest_cannot_consume_or_fence_a_valid_review(self):
        self.generate();p=self.preview()
        with patch.object(self.service,'run_scoped_edit',wraps=self.service.run_scoped_edit) as run:
            for bad in (None,False,b'',[],{},''):
                with self.assertRaises(ValueError):
                    self.manager.apply(p['preview_id'],bad)
            run.assert_not_called()
        self.assertFalse(self.manager._ticket(p['preview_id'])['used'])
        self.assertEqual(self.status()['status'],'not_attempted')
        self.assertEqual(self.apply(p)['status'],'applied')

    def test_discard_close_and_expiry_at_last_capacity_check_prevent_admission(self):
        self.generate()
        original=self.h._load
        for action in ('expire','discard','close'):
            with self.subTest(action=action):
                p=self.preview();key=p['preview_id'];ticket=self.manager._ticket(key)
                def late_change():
                    state=original()
                    if action=='expire':self.clock[0]=ticket['expires']
                    elif action=='discard':self.manager.discard(key)
                    else:self.manager.close()
                    return state
                with patch.object(self.h,'_load',late_change), \
                        patch.object(self.service,'run_scoped_edit',wraps=self.service.run_scoped_edit) as run:
                    with self.assertRaisesRegex(ValueError,'expired|closed'):
                        self.apply(p)
                    run.assert_not_called()
                self.assertFalse(ticket['used'])
                self.assertIsNone(self.service.commands.inspect(self.application_id)['record'])
                self.assertEqual(self.target.read_bytes(),b'Keep BLUE.')
                self.assertFalse(list(self.target.parent.glob('.aurora-original-*')))

    def test_two_overlapping_uses_share_one_direct_dispatch_and_one_backup(self):
        self.generate();p=self.preview()
        owner=self.manager._check_owner;entered=threading.Event();release=threading.Event()
        outcomes=[];errors=[]
        def delayed(ticket):
            owner(ticket)
            if threading.current_thread() is first:
                entered.set()
                if not release.wait(20):raise TimeoutError('Fixture did not release waiting Apply.')
        def apply_first():
            try:outcomes.append(self.apply(p))
            except BaseException as error:errors.append(error)
        first=threading.Thread(target=apply_first,name='delayed-edit-review')
        with patch.object(self.manager,'_check_owner',delayed), \
                patch.object(self.service,'run_scoped_edit',wraps=self.service.run_scoped_edit) as run:
            first.start()
            try:
                self.assertTrue(entered.wait(5))
                result=self.apply(p)
                self.assertFalse(result['duplicate_suppressed'])
            finally:
                release.set()
                first.join(20)
            self.assertFalse(first.is_alive())
            self.assertFalse(errors,errors)
            self.assertTrue(outcomes[0]['duplicate_suppressed'])
            self.assertEqual(outcomes[0]['result_reference'],result['result_reference'])
            self.assertEqual(run.call_count,1)
        self.assertEqual(self.target.read_bytes(),b'new bytes')
        self.assertEqual(len(list(self.target.parent.glob('.aurora-original-*'))),1)

    def test_large_history_cancel_at_capacity_read_does_not_borrow_next_token(self):
        from tests.offline_chat_pressure import seed
        seed(self.h,480,16000)
        self.generate();preview=self.preview()
        ticket=self.manager._ticket(preview['preview_id'])
        original=self.h._load
        for explicit in (True,False):
            token=self.rt.COMMAND_WORK.current()
            def cancelled():
                state=original()
                self.assertTrue(self.rt.COMMAND_WORK.cancel_if_current(token,'cancel during capacity check'))
                return state
            options=dict(check=token.check) if explicit else {}
            with self.subTest(explicit=explicit),patch.object(self.h,'_load',side_effect=cancelled), \
                    patch.object(self.service,'run_scoped_edit',wraps=self.service.run_scoped_edit) as run:
                with self.assertRaises(WorkCancelled):
                    self.manager.apply(preview['preview_id'],preview['review_sha256'],**options)
                run.assert_not_called()
            self.assertFalse(ticket['used'])
            self.assertFalse(self.rt.COMMAND_WORK.current().event.is_set())
            self.assertIsNone(self.service.commands.inspect(self.application_id)['record'])
            self.assertEqual(self.target.read_bytes(),b'Keep BLUE.')
            self.assertFalse(list(self.target.parent.glob('.aurora-original-*')))
        # A later, deliberate operator action can use the still-current review.
        completed=self.apply(preview)
        self.assertEqual(completed['status'],'applied')
        self.assertEqual(Path(completed['backup']['path']).read_bytes(),b'Keep BLUE.')
        self.assertTrue(self.apply(preview)['duplicate_suppressed'])
        self.assertEqual(len(list(self.target.parent.glob('.aurora-original-*'))),1)

    def test_consumed_review_expiry_does_not_interrupt_authorized_write(self):
        self.generate();p=self.preview();write=_WindowsWriter.write
        def later(api,handle,data):self.clock[0]=301;return write(api,handle,data)
        with patch.object(_WindowsWriter,'write',later):self.assertEqual(self.apply(p)['status'],'applied')
        with self.assertRaises(ValueError):self.apply(p)
        self.assertEqual(self.status()['status'],'applied')
    def test_no_change_is_previewable_but_not_a_write(self):
        self.generate(text='Keep BLUE.');p=self.preview();self.assertTrue(p['no_change']);self.assertFalse(p['application_available'])
        with self.assertRaises(ValueError):self.apply(p)
        self.assertEqual(self.status()['status'],'not_attempted')
    def test_changed_revision_after_preview_preserves_external_bytes(self):
        self.generate();p=self.preview();self.target.write_bytes(b'EXTERNAL CHANGE')
        out=self.apply(p);self.assertEqual(out['status'],'uncertain');self.assertEqual(self.target.read_bytes(),b'EXTERNAL CHANGE')
        self.assertFalse(list(self.target.parent.glob('.aurora-original-*')))
    def test_same_bytes_replacement_identity_is_rejected_under_write_handle(self):
        self.generate();p=self.preview();old=self.target.read_bytes();retained=self.target.with_suffix('.old');self.target.rename(retained);self.target.write_bytes(old)
        out=self.apply(p);self.assertEqual(out['status'],'uncertain');self.assertEqual(self.target.read_bytes(),old)
        self.assertFalse(list(self.target.parent.glob('.aurora-original-*')))
    def test_same_bytes_replacement_before_preview_cannot_mint_ticket(self):
        self.generate();old=self.target.read_bytes();self.target.rename(self.target.with_suffix('.old'));self.target.write_bytes(old)
        with self.assertRaises(ValueError):self.preview()
        self.assertEqual(self.status()['status'],'not_attempted')
    def test_explicit_editor_policy_change_after_preview_invalidates_review(self):
        self.generate();p=self.preview();self.service.disk_only=False
        with self.assertRaises(ValueError):self.apply(p)
        self.assertEqual(self.target.read_bytes(),b'Keep BLUE.')
        self.service.disk_only=True
    def test_history_change_after_preview_invalidates_without_admission(self):
        self.generate();p=self.preview();row,_,_=self.b.b.b.c.enqueue(request='independent',text='Unrelated new context')
        self.h.record_input(row['entry_id'],row['version'])
        with self.assertRaises(ChatCatalogBlocked):self.apply(p)
        self.assertEqual(self.status()['status'],'not_attempted')
    def test_cross_source_content_change_during_preview_does_not_return_partial(self):
        self.generate();original=_WindowsFiles.read;changed=[]
        def read(api,handle,count):
            data=original(api,handle,count)
            if data and not changed:changed.append(True);self.rt.COMMAND_WORK.cancel('cancel preview')
            return data
        with patch.object(_WindowsFiles,'read',read),self.assertRaises(WorkCancelled):self.preview()
        self.assertFalse(self.manager.previews);self.assertFalse(list(self.target.parent.glob('.aurora-original-*')))
    def test_ancestor_walk_history_change_prevents_preview_target_read(self):
        self.generate()
        original=_WindowsFiles.open_directory_lease;changed=[]
        main=threading.get_ident()
        def opening(api,path):
            if threading.get_ident()!=main and not changed:
                changed.append(True)
                self.h.save_context(dict(instructions='changed',references=[]),
                    expected_version=self.h.context()['version'],request_id='during-preview')
            return original(api,path)
        with patch.object(_WindowsFiles,'open_directory_lease',opening), \
                patch.object(_WindowsFiles,'read',side_effect=AssertionError('unexpected file read')) as read:
            with self.assertRaisesRegex(ChatCatalogBlocked,'History changed'):self.preview()
        self.assertTrue(changed);read.assert_not_called()
        self.assertFalse(self.manager.previews)
        self.assertEqual(self.status()['status'],'not_attempted')

    def test_history_change_in_writer_parent_walk_blocks_target_before_backup(self):
        self.generate();p=self.preview()
        original=_WindowsWriter.open;changed=[]
        def opening(api,path,directory):
            if directory and not changed:
                changed.append(True)
                self.h.save_context(dict(instructions='external change',references=[]),
                    expected_version=self.h.context()['version'],request_id='after-approval')
            return original(api,path,directory)
        with patch.object(_WindowsWriter,'open',opening), \
                patch.object(_WindowsWriter,'open_target',side_effect=AssertionError('unexpected target access')) as target:
            result=self.apply(p)
        self.assertTrue(changed);target.assert_not_called()
        self.assertEqual(result['status'],'uncertain')
        self.assertTrue(self.apply(p)['duplicate_suppressed'])
        self.assertEqual(self.target.read_bytes(),b'Keep BLUE.')
        self.assertFalse(list(self.target.parent.glob('.aurora-original-*')))

    def test_chat_intent_ack_loss_fences_target_before_any_write(self):
        self.generate();p=self.preview();append=self.h._store.append
        def lost(*a,**kw):
            value=append(*a,**kw)
            if a[1]==INTENT:raise OSError('lost intent acknowledgement')
            return value
        with patch.object(self.h._store,'append',lost):
            with self.assertRaises(Exception):self.apply(p)
        self.assertEqual(self.target.read_bytes(),b'Keep BLUE.');self.assertFalse(list(self.target.parent.glob('.aurora-original-*')))
        record=self.service.commands.inspect(self.application_id)['record'];self.assertIsNone(record['terminal_receipt'])
        self.assertIn('scoped_write_target',[x['progress_id'] for x in record['progress']])
    def test_direct_result_ack_loss_remains_uncertain_and_blocks_new_candidate(self):
        self.generate();p=self.preview();journal=self.service.commands.routes.journal;save=journal.record_progress
        def lost(value):
            result=save(value)
            if value['progress_id']=='direct_result_observed':raise OSError('lost result acknowledgement')
            return result
        with patch.object(journal,'record_progress',lost):out=self.apply(p)
        self.assertEqual(out['status'],'uncertain');self.assertEqual(self.target.read_bytes(),b'new bytes')
        self.reselect();self.generate(request='two',text='second proposal')
        with self.assertRaisesRegex(ValueError,'Unresolved direct write'):self.preview()
        self.assertEqual(self.target.read_bytes(),b'new bytes')
    def test_chat_result_ack_loss_reopens_applied_without_reexecution(self):
        self.generate();p=self.preview();append=self.h._store.append
        def lost(*a,**kw):
            value=append(*a,**kw)
            if a[1]==RESULT:raise OSError('lost result acknowledgement')
            return value
        with patch.object(self.h._store,'append',lost),self.assertRaises(OSError):self.apply(p)
        self.b.b.reopen();self.catalog=self.b.b.b.c.catalog;self.h=self.b.b.b.h
        self.manager.close();self.manager=ChatEditApplications(self.rt,self.catalog);self.addCleanup(self.manager.close)
        with patch.object(_WindowsWriter,'open_target',side_effect=AssertionError('no replay')):
            out=self.status();self.assertEqual(out['status'],'applied');self.assertFalse(out['chat_publication_gap'])
        with self.assertRaises(ValueError):self.apply(p)
    def test_missing_chat_result_can_sync_metadata_without_source_read(self):
        self.generate();p=self.preview();append=self.h._store.append
        def fail(*a,**kw):
            if a[1]==RESULT:raise OSError('not saved')
            return append(*a,**kw)
        with patch.object(self.h._store,'append',fail),self.assertRaises(OSError):self.apply(p)
        self.b.b.reopen();self.catalog=self.b.b.b.c.catalog;self.h=self.b.b.b.h
        self.manager.close();self.manager=ChatEditApplications(self.rt,self.catalog);self.addCleanup(self.manager.close)
        self.target.unlink()
        with patch.object(_WindowsFiles,'read',side_effect=AssertionError('no reread')):
            self.assertTrue(self.status()['chat_publication_gap']);out=self.manager.sync(self.chat,self.reference)
        self.assertEqual(out['status'],'applied');self.assertFalse(out['chat_publication_gap'])
    def test_operator_actions_and_model_denial(self):
        self.generate();fields=dict(chat_id=self.chat,candidate_reference=self.reference,editor_policy='disk_only_authorized')
        self.assertFalse(self.b.call('preview_edit',is_user=False,**fields)['success'])
        p=self.b.call('preview_edit',**fields);self.assertTrue(p['success'],p);p=p['readback']
        page=self.b.call('read_edit_preview',chat_id=self.chat,preview_id=p['preview_id'],section='after',offset=0,limit=2048)
        self.assertEqual(page['readback']['text'],'new bytes')
        out=self.b.call('apply_edit',chat_id=self.chat,preview_id=p['preview_id'],review_sha256=p['review_sha256'])
        self.assertTrue(out['success'],out);self.assertEqual(out['readback']['status'],'applied');self.assertIsNone(self.b.b.operator.active)
    def test_exact_operator_cancel_preserves_partial_effect_and_verified_backup(self):
        self.generate();p=self.b.call('preview_edit',chat_id=self.chat,candidate_reference=self.reference,editor_policy='disk_only_authorized')['readback']
        entered=threading.Event();release=threading.Event();seen=[];write=_WindowsWriter.write
        def blocked(api,handle,data):
            if data==b'new bytes':
                count=write(api,handle,data[:1]);entered.set();release.wait(4);return count
            return write(api,handle,data)
        def control():
            if entered.is_set() and not seen:
                binding=self.h._load()['workspace_lifecycle'];entry=next(iter(binding.values()))['binding']['entry_id']
                seen.append(self.b.call('cancel_run',chat_id=self.chat,entry_id=entry));release.set()
        self.rt.service_runtime_control_during_model_wait=control
        try:
            with patch.object(_WindowsWriter,'write',blocked),self.assertRaises(WorkCancelled):
                self.b.call('apply_edit',chat_id=self.chat,preview_id=p['preview_id'],review_sha256=p['review_sha256'])
        finally:release.set()
        self.assertTrue(seen[0]['success']);self.assertIsNone(self.b.b.operator.active)
        view=self.status();self.assertEqual(view['status'],'uncertain');self.assertTrue(view['backup']['verified'])
        self.assertEqual(Path(view['backup']['path']).read_bytes(),b'Keep BLUE.');self.assertNotEqual(self.target.read_bytes(),b'new bytes')
        self.assertTrue(self.service.future.done())
    def test_preview_restart_requires_fresh_review_but_never_rekeys_applied_work(self):
        self.generate();p=self.preview();self.manager.close();self.reselect()
        self.manager=ChatEditApplications(self.rt,self.catalog);self.addCleanup(self.manager.close)
        with self.assertRaises(ValueError):self.apply(p)
        fresh=self.preview();self.assertNotEqual(fresh['preview_id'],p['preview_id']);self.assertEqual(fresh['application_id'],p['application_id'])
        self.assertEqual(self.apply(fresh)['status'],'applied')
        again=self.preview();self.assertFalse(again['preview_available']);self.assertEqual(again['status'],'applied')


if __name__=='__main__':unittest.main()
