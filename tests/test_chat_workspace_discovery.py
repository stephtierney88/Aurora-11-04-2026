"""Read-only observations share direct ownership; originals use saved history only."""
from copy import deepcopy
import hashlib
import json
import os
import threading
import unittest
from unittest.mock import patch

from aurora_chat_workspace_discovery import execute_observation,checked_paths
from aurora_direct_files import _WindowsFiles,MAX_SOURCE_BYTES
from aurora_runtime_work import WorkCancelled
from tests import test_chat_workspace_runtime as fixtures
from tests import test_chat_workspace_review_panel as gui_fixtures
from tests.test_chat_workspace_results import read_call


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.b=fixtures.WorkspaceRuntimeTests();self.b.setUp();self.addCleanup(self.b.doCleanups)
        self.selection=self.b.select();self.rt=self.b.rt;self.workspace=self.b.b.d.workspace;self.service=self.b.b.service
    def call(self,action,**fields):
        return execute_observation(self.rt,self.b.b.c.catalog,self.b.b.c.a,action,fields,check=self.rt.COMMAND_WORK.current().check)
    def browse(self,anchor=None,directory='.'):return self.call('browse_workspace',anchor=anchor,directory=directory)
    def discover(self,anchor,paths=None):return self.call('discover_workspace',anchor=anchor,paths=paths or ['input.txt'])

    def test_listing_is_nonrecursive_metadata_only_and_preserves_legacy_output(self):
        (self.workspace/'folder').mkdir();(self.workspace/'folder'/'nested.txt').write_text('hidden')
        self.service.output=b'legacy';self.service.result={'request_id':'legacy'}
        with patch.object(_WindowsFiles,'read',side_effect=AssertionError('listing opened contents')):v=self.browse()
        self.assertEqual({e['name'] for e in v['entries']},{'input.txt','folder'});self.assertFalse(v['file_contents_read']);self.assertFalse(self.b.calls)
        self.assertEqual({e['name']:e['kind'] for e in v['entries']},{'input.txt':'file','folder':'folder'})
        self.assertEqual(self.service.output,b'legacy');self.assertEqual(self.service.result,{'request_id':'legacy'})
        self.assertEqual(self.b.b.q.pending()['total'],0)

    def test_bounded_revision_returns_hash_and_size_without_source_bytes(self):
        anchor=self.browse()['anchor'];v=self.discover(anchor);o=v['observations'][0];data=(self.workspace/'input.txt').read_bytes()
        self.assertEqual(o['expected_sha256'],hashlib.sha256(data).hexdigest());self.assertEqual(o['source_bytes'],len(data));self.assertFalse(o['file_contents_returned'])
        self.assertNotIn('private-token',json.dumps(v));self.assertEqual(v['verified_bytes'],len(data));self.assertFalse(self.b.calls)

    def test_exact_nested_folder_and_empty_file(self):
        (self.workspace/'nested').mkdir();(self.workspace/'nested'/'empty.txt').write_bytes(b'')
        a=self.browse()['anchor'];v=self.browse(a,'nested');self.assertEqual(v['entries'][0]['path'],'nested/empty.txt')
        result=self.discover(a,['nested/empty.txt']);self.assertEqual(result['verified_bytes'],0);self.assertEqual(result['observations'][0]['expected_sha256'],hashlib.sha256(b'').hexdigest())

    def test_paths_and_unselected_anchor_reject_without_reads(self):
        a=self.browse()['anchor'];variants=[]
        for field,value in [('service_id','other'),('binding_sha256','1'*64),('session_id','other')]:
            changed=deepcopy(a);changed[field]=value;variants.append(changed)
        changed=deepcopy(a);changed['scope']['chat_id']=self.b.b.c.b;variants.append(changed)
        with patch.object(_WindowsFiles,'read',side_effect=AssertionError('foreign read')):
            for changed in variants:
                with self.assertRaises(ValueError):self.discover(changed)
            for paths in [['../escape'],['C:/outside'],['input.txt','INPUT.TXT'],['input.txt:stream']]:
                with self.assertRaises(ValueError):self.discover(a,paths)

    def test_changed_root_identity_is_refused(self):
        a=self.browse()['anchor'];a['workspace_identity']['file_id']+=1
        with patch.object(_WindowsFiles,'read',side_effect=AssertionError('changed root read')):
            with self.assertRaises(ValueError):self.discover(a)

    def test_large_directory_and_file_fail_without_partial_results(self):
        a=self.browse()['anchor']
        for i in range(129):(self.workspace/f'f{i}').touch()
        limited=self.browse(a);self.assertFalse(limited['listing_complete']);self.assertEqual(limited['entries'],[])
        self.assertEqual(self.discover(limited['anchor'])['observations'][0]['path'],'input.txt')
        with (self.workspace/'large').open('wb') as f:f.truncate(MAX_SOURCE_BYTES+1)
        with patch.object(_WindowsFiles,'read',side_effect=AssertionError('oversized source read')):
            with self.assertRaisesRegex(ValueError,'verification_bound'):self.discover(a,['large'])

    def test_total_verification_budget_is_shared_across_files(self):
        a=self.browse()['anchor'];(self.workspace/'first').write_bytes(b'a'*(9*1024*1024));(self.workspace/'second').write_bytes(b'b'*(9*1024*1024))
        with self.assertRaisesRegex(ValueError,'verification_bound'):self.discover(a,['first','second'])
        self.assertIsNone(self.service.output);self.assertIsNone(self.service.active_call)

    def test_hardlinks_are_blocked_in_listing_and_discovery(self):
        os.link(self.workspace/'input.txt',self.workspace/'alias.txt');v=self.browse()
        self.assertTrue(all(e['kind']=='blocked' for e in v['entries']))
        with self.assertRaisesRegex(ValueError,'hard_link'):self.discover(v['anchor'])

    def test_execution_lock_authorization_and_changed_service_reject(self):
        a=self.browse()['anchor'];self.b.b.c.locked.add('execution')
        with self.assertRaisesRegex(ValueError,'locked'):self.discover(a)
        self.b.b.c.locked.clear();self.b.b.c.authorized=False
        with self.assertRaisesRegex(ValueError,'authorization'):self.discover(a)
        self.b.b.c.authorized=True;old=self.service.service_id;self.service.service_id='changed'
        with self.assertRaises(ValueError):self.discover(a)
        self.service.service_id=old

    def test_permission_loss_after_hash_withholds_observation(self):
        a=self.browse()['anchor'];original=_WindowsFiles.read
        def revoke(api,*args):
            value=original(api,*args);self.b.b.c.authorized=False;return value
        with patch.object(_WindowsFiles,'read',revoke):
            with self.assertRaisesRegex(ValueError,'authorization'):self.discover(a)
        self.b.b.c.authorized=True;self.assertIsNone(self.service.output)

    def test_association_callback_is_outside_service_lock(self):
        a=self.browse()['anchor']
        def current():self.assertFalse(self.service.lock._is_owned())
        v=self.service.observe_workspace('discover_workspace',dict(anchor=a,paths=['input.txt']),self.rt.COMMAND_WORK.token(),
            association=current,scope=a['scope'],session_id=a['session_id'])
        self.assertTrue(v['observations'])

    def test_cancelled_uncooperative_read_retains_busy_slot_until_drain(self):
        a=self.browse()['anchor'];entered=threading.Event();release=threading.Event();errors=[];original=_WindowsFiles.read
        self.addCleanup(release.set)
        def slow(api,*args):entered.set();release.wait(8);return original(api,*args)
        def run():
            try:self.discover(a)
            except BaseException as e:errors.append(e)
        with patch.object(_WindowsFiles,'read',slow):
            t=threading.Thread(target=run);t.start();self.addCleanup(t.join,10);self.assertTrue(entered.wait(3))
            self.rt.COMMAND_WORK.cancel('fixture');t.join(4);self.assertFalse(t.is_alive());self.assertTrue(any(isinstance(e,WorkCancelled) for e in errors))
            self.assertTrue(self.service.status()['busy'])
            with self.assertRaisesRegex(ValueError,'draining'):self.browse()
            release.set()
            with self.assertRaises(WorkCancelled):self.service.future.result(timeout=4)
        self.assertIsNone(self.service.output)

    def test_operator_actions_are_not_model_capabilities(self):
        for is_user in [False,True]:
            result=self.b.call('browse_workspace',is_user=is_user,chat_id=self.b.b.c.a,anchor=None,directory='.')
            self.assertEqual(result['success'],is_user)
        self.assertFalse(self.b.calls);self.assertEqual(self.b.b.q.pending()['total'],0)


class DiscoveryGuiTests(unittest.TestCase):
    def setUp(self):
        self.g=gui_fixtures.WorkspaceReviewTests();self.g.setUp();self.addCleanup(self.g.doCleanups)
        self.c=self.g.c;self.b=self.g.b;self.c.review_workspace();self.review=self.c.workspace_review;self.review.withdraw()
    def browser(self):
        self.review.browse();browser=self.review.browser;browser.withdraw();self.g.drain();return browser
    def discover(self,browser):
        browser.exact.set('input.txt');browser.discover();self.g.drain();self.assertIsNotNone(browser.observed,browser.message.get())

    def test_browse_discover_use_prepare_are_separate_no_inference(self):
        b=self.browser();self.assertIn('Selected workspace:',b.root_note.get());self.discover(b)
        self.assertEqual(self.review.editor.get('1.0','end-1c'),'[]');b.use();self.assertIsNone(self.review.prepared)
        sources=json.loads(self.review.editor.get('1.0','end-1c'));self.assertEqual(sources[0]['path'],'input.txt')
        self.review.prepare();self.g.drain();self.assertIsNotNone(self.review.prepared);self.assertFalse(self.b.calls);self.assertFalse(self.c.workspace.get())
        self.review.apply();self.assertTrue(self.c.workspace.get())

    def test_changed_revision_shows_previous_and_requires_explicit_use(self):
        self.review.editor.delete('1.0','end');self.review.editor.insert('1.0',json.dumps(self.g.sources));old=self.review.editor.get('1.0','end-1c')
        (self.b.b.d.workspace/'input.txt').write_bytes(b'Changed file');b=self.browser();self.discover(b)
        self.assertIn('Previous:',b.output.get('1.0','end'));self.assertEqual(self.review.editor.get('1.0','end-1c'),old)
        b.use();new=json.loads(self.review.editor.get('1.0','end-1c'))[0];self.assertNotEqual(new['expected_sha256'],self.g.sources[0]['expected_sha256']);self.assertEqual(new['source_id'],'source')

    def test_windows_separator_spelling_keeps_previous_revision_visible(self):
        folder=self.b.b.d.workspace/'nested';folder.mkdir();(folder/'input.txt').write_bytes(b'Updated')
        declared=dict(self.g.sources[0],path='nested\\input.txt');self.review.editor.delete('1.0','end');self.review.editor.insert('1.0',json.dumps([declared]))
        b=self.browser();b.exact.set('nested/input.txt');b.discover();self.g.drain()
        self.assertIn('Previous:',b.output.get('1.0','end'));self.assertEqual(b.observed[0]['source_id'],declared['source_id'])

    def test_manifest_edit_or_chat_change_cannot_apply_observation(self):
        b=self.browser();self.discover(b);self.review.editor.insert('end',' ');b.use();self.assertFalse(b.closed);self.assertIn('Manifest changed',b.message.get())
        self.g.choose(self.b.b.c.b);b.use();self.assertFalse(b.closed);self.assertFalse(self.c.workspace.get())

    def test_late_closed_browser_cannot_replace_manifest(self):
        b=self.browser();b.exact.set('input.txt');b.discover();b.destroy();self.g.drain()
        self.assertEqual(self.review.editor.get('1.0','end-1c'),'[]')

    def test_old_controller_keeps_manual_manifest(self):
        self.c.host.owner['capabilities'].remove('workspace_file_discovery');self.review.destroy();self.c.review_workspace();d=self.c.workspace_review;d.withdraw()
        self.assertEqual(str(d.browse_button['state']),'disabled');d.browse();self.assertIsNone(d.browser)

    def test_large_root_keeps_exact_file_fallback_without_partial_listing(self):
        for i in range(129):(self.b.b.d.workspace/f'f{i}').touch()
        b=self.browser();self.assertFalse(b.entries);self.assertIn('no partial listing',b.message.get())
        self.discover(b);self.assertEqual(b.observed[0]['path'],'input.txt')

    def executed(self,fail=False):
        self.review.destroy();row=self.g.queue()
        if fail:(self.b.b.d.workspace/'input.txt').write_text('changed')
        self.b.script=lambda _:fixtures.proposal(read_call()) if len(self.b.calls)==1 else fixtures.final()
        self.c.run_selected();self.g.drain()
        if fail:self.c.host.refresh();self.g.drain();self.g.choose(self.b.b.c.a);self.c.inspect_queue(0);self.g.drain()
        self.c.queue.selection_set(row['entry_id']);self.c.inspect_reader();self.g.drain();self.c.inspect_call_originals();d=self.c.call_originals;d.withdraw();return d

    def test_call_originals_use_saved_events_after_source_is_deleted(self):
        d=self.executed();(self.b.b.d.workspace/'input.txt').unlink();before=len(self.b.calls)
        with patch.object(_WindowsFiles,'read',side_effect=AssertionError('original reread workspace')):
            for part in ('Response','Call','Result'):
                d.part.set(part);d.changed();d.read(0);self.g.drain();self.assertIn('chat_workspace_',d.output.get('1.0','end'));self.assertIn('Saved history only',d.message.get())
            if d.next_offset is not None:d.read(d.next_offset);self.g.drain()
        self.assertEqual(len(self.b.calls),before)

    def test_gap_has_no_result_button_but_call_original_remains(self):
        d=self.executed(True);self.assertEqual(str(d.read_button['state']),'disabled');self.assertIn('publication gap',d.message.get())
        d.part.set('Call');d.changed();d.read(0);self.g.drain();self.assertIn('chat_workspace_call',d.output.get('1.0','end'))

    def test_changed_selection_or_closed_original_view_discards_late_readback(self):
        d=self.executed();d.read(0);d.part.set('Call');d.changed();self.g.drain();self.assertEqual(d.output.get('1.0','end-1c'),'')
        d.read(0);d.destroy();self.g.drain();self.assertEqual(len(self.b.calls),2)


if __name__=='__main__':unittest.main()
