"""Owned synthetic Chat catalog proofs; no runtime, provider or native UI."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import aurora_chat_catalog as catalog
from aurora_agent_storage import AgentStorageOwner, AgentStorageBlocked
from aurora_control_plane import control_plane_paths, read_jsonl_from

OWNED = []


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='aurora-chat338-')
        self.base = Path(self.temp.name);self.root=self.base/'catalog';self.legacy=self.base/'legacy'
        self.legacy.mkdir();(self.legacy/'original.txt').write_text('Untouched legacy history/settings')
        self.owners=[];self.children=[]
        self.addCleanup(self.cleanup)

    def cleanup(self):
        for owner in reversed(self.owners):owner.close()
        for child in self.children:
            if child.poll() is None:child.terminate();child.wait(timeout=5)
        self.temp.cleanup();self.assertFalse(self.base.exists())

    def owner(self, root=None, **kw):
        owner=catalog.ChatCatalog(root or self.root,legacy_root=self.legacy,**kw);self.owners.append(owner);return owner

    def journal(self):return control_plane_paths(self.root)['mutation_log']
    def metadata_path(self,row):return Path(row['metadata']['root'])/catalog.CHAT_MARKER

    def test_create_separates_same_titles_and_keeps_legacy_inert(self):
        before=(self.legacy/'original.txt').read_bytes()
        owner=self.owner();empty=owner.list_chats()
        self.assertEqual(empty['total'],0);self.assertFalse(empty['legacy']['imported'])
        self.assertIsNone(empty['legacy']['runtime_selected'])  # Not observed, not an inactive-runtime claim.
        a=owner.create('Same title',request_id='first');b=owner.create('Same title',request_id='second')
        self.assertNotEqual(a['chat']['chat_id'],b['chat']['chat_id'])
        for created in (a,b):
            row=created['chat'];self.assertEqual(row['status'],'created');self.assertFalse(created['receipt']['runtime_activation'])
            for slot in row['metadata']['slots'].values():self.assertEqual(list(Path(slot['path']).iterdir()),[])
        self.assertEqual((self.legacy/'original.txt').read_bytes(),before)
        self.assertEqual(set(p.name for p in self.legacy.iterdir()),{'original.txt'})
        self.assertNotIn('route_intent',a['chat']['metadata'])

    def test_reopen_identity_and_duplicate_receipt_without_writes(self):
        owner=self.owner();first=owner.create('Remember me',request_id='request-A');before=self.journal().read_bytes();owner.close()
        owner=self.owner();row=owner.inspect(first['chat']['chat_id']);self.assertEqual(row,first['chat'])
        replay=owner.create('Remember me',request_id='request-A')
        self.assertEqual(replay['decision'],'duplicate_terminal');self.assertEqual(replay['terminal_receipt'],first['receipt'])
        self.assertFalse(replay['replay_attempted']);self.assertEqual(before,self.journal().read_bytes())

    def test_changed_title_conflicts_under_reserved_request(self):
        owner=self.owner();first=owner.create('Original',request_id='same');before=self.journal().read_bytes()
        result=owner.create('Changed',request_id='same')
        self.assertEqual(result['decision'],'request_conflict');self.assertEqual(owner.list_chats()['total'],1)
        self.assertEqual(owner.inspect(first['chat']['chat_id'])['metadata']['title'],'Original')
        self.assertEqual(before,self.journal().read_bytes())

    def test_same_request_in_distinct_catalogs_cannot_alias_chat_identity(self):
        a=self.owner().create('Title',request_id='same')
        b=self.owner(self.base/'other').create('Title',request_id='same')
        self.assertNotEqual(a['chat']['chat_id'],b['chat']['chat_id'])

    def test_detached_paging_and_lookup_never_read_slot_bodies(self):
        owner=self.owner();a=owner.create('A',request_id='a');owner.create('B',request_id='b')
        body=Path(a['chat']['metadata']['slots']['history']['path'])/'private.bin';body.write_bytes(b'not json\x00')
        original=Path.open
        def guarded(path,*args,**kw):
            if path==body:self.fail('Catalog must not read private slot bodies')
            return original(path,*args,**kw)
        with patch.object(Path,'open',guarded):page=owner.list_chats(limit=1);owner.inspect(a['chat']['chat_id'])
        self.assertEqual(page['total'],2);self.assertEqual(page['omitted_after'],1)
        page['entries'][0]['metadata']['title']='caller mutation'
        self.assertEqual(owner.inspect(a['chat']['chat_id'])['metadata']['title'],'A')
        self.assertEqual(owner.list_chats(offset=9)['entries'],[])
        with self.assertRaises(ValueError):owner.inspect('legacy')

    def test_invalid_requests_do_not_reserve_or_create(self):
        owner=self.owner()
        for title in ('',' blank','bad\ntext','x'*161,False):
            with self.subTest(title=title),self.assertRaises((ValueError,TypeError)):owner.create(title,request_id='bad')
        for value in ('',' whitespace','../escape','x'*97,None,'ends-'):
            with self.subTest(value=value),self.assertRaises(ValueError):owner.create('Valid',request_id=value)
        self.assertFalse(self.journal().exists());self.assertEqual(owner.list_chats()['total'],0)
        for kw in ({'offset':True},{'offset':-1},{'limit':0},{'limit':129},{'limit':False}):
            with self.assertRaises(ValueError):owner.list_chats(**kw)

    def test_capacity_keeps_existing_duplicate_available(self):
        owner=self.owner()
        with patch.object(catalog,'MAX_CHATS',2):
            owner.create('A',request_id='a');owner.create('B',request_id='b')
            with self.assertRaises(catalog.ChatCatalogBlocked):owner.create('C',request_id='c')
            self.assertEqual(owner.create('A',request_id='a')['decision'],'duplicate_terminal')

    def test_cancel_before_reservation_has_no_effect(self):
        owner=self.owner()
        def cancel():raise RuntimeError('cancelled')
        with self.assertRaisesRegex(RuntimeError,'cancelled'):owner.create('A',request_id='a',check=cancel)
        self.assertFalse(self.journal().exists());self.assertEqual(owner.list_chats()['total'],0)

    def test_close_from_cancellation_callback_cannot_continue_writing(self):
        owner=self.owner();calls=[]
        def close():
            calls.append(True)
            if len(calls)==2:owner.close()
        with self.assertRaises(catalog.ChatCatalogBlocked):owner.create('A',request_id='a',check=close)
        reopened=self.owner();row=reopened.list_chats()['entries'][0]
        self.assertEqual(row['status'],'uncertain');self.assertFalse((self.root/row['chat_id']).exists())

    def test_cancel_after_reservation_stays_uncertain_without_replay(self):
        owner=self.owner();calls=[]
        def cancel():
            calls.append(True)
            if len(calls)==2:raise RuntimeError('cancelled after reserve')
        with self.assertRaises(RuntimeError):owner.create('A',request_id='a',check=cancel)
        with self.assertRaises(catalog.ChatCatalogBlocked):owner.list_chats()
        owner.close();owner=self.owner();row=owner.list_chats()['entries'][0]
        self.assertEqual(row['status'],'uncertain');self.assertIsNone(row['metadata'])
        before=self.journal().read_bytes();self.assertEqual(owner.create('A',request_id='a')['decision'],'duplicate_uncertain')
        self.assertEqual(before,self.journal().read_bytes());self.assertFalse((self.root/row['chat_id']).exists())

    def test_metadata_written_but_receipt_failed_is_not_completion(self):
        owner=self.owner()
        with patch.object(owner._journal,'record_terminal',side_effect=OSError('receipt failure')):
            with self.assertRaises(OSError):owner.create('A',request_id='a')
        owner.close();owner=self.owner();row=owner.list_chats()['entries'][0]
        self.assertEqual(row['status'],'uncertain');self.assertIsNotNone(row['metadata']);self.assertIsNone(row['receipt'])
        self.assertEqual(owner.create('A',request_id='a')['decision'],'duplicate_uncertain')

    def test_lost_terminal_ack_recovers_exact_historical_receipt(self):
        owner=self.owner();original=owner._journal.record_terminal
        def lost(receipt):original(receipt);raise OSError('lost ack')
        with patch.object(owner._journal,'record_terminal',lost):
            with self.assertRaises(OSError):owner.create('A',request_id='a')
        owner.close();owner=self.owner();self.assertEqual(owner.list_chats()['entries'][0]['status'],'created')
        self.assertEqual(owner.create('A',request_id='a')['decision'],'duplicate_terminal')

    def test_torn_journal_is_preserved_and_refused(self):
        owner=self.owner();owner.create('A',request_id='a');owner.close()
        with self.journal().open('ab') as f:f.write(b'{"partial":')
        before=self.journal().read_bytes()
        with self.assertRaises(catalog.ChatCatalogBlocked):self.owner()
        self.assertEqual(self.journal().read_bytes(),before)

    def test_corrupt_metadata_is_not_repaired_or_recreated(self):
        owner=self.owner();row=owner.create('A',request_id='a')['chat'];owner.close();path=self.metadata_path(row)
        value=json.loads(path.read_text());value['title']='Tampered';path.write_text(json.dumps(value))
        with self.assertRaises(catalog.ChatCatalogBlocked):self.owner()
        self.assertEqual(json.loads(path.read_text())['title'],'Tampered')

    def test_missing_completed_slot_cannot_be_recreated(self):
        owner=self.owner();row=owner.create('A',request_id='a')['chat'];slot=Path(row['metadata']['slots']['queue']['path']);slot.rmdir()
        with self.assertRaises(FileNotFoundError):owner.inspect(row['chat_id'])
        self.assertFalse(slot.exists())

    def test_foreign_root_and_reserved_overlap_are_nonmutating(self):
        self.root.mkdir();(self.root/'unrelated.txt').write_text('keep')
        with self.assertRaises(FileNotFoundError):self.owner()
        self.assertEqual(set(p.name for p in self.root.iterdir()),{'unrelated.txt'})
        with self.assertRaises(catalog.ChatCatalogBlocked):self.owner(self.legacy/'nested')
        self.assertFalse((self.legacy/'nested').exists())
        with self.assertRaises(catalog.ChatCatalogBlocked):self.owner(self.base/'reserved',reserved_roots=[str(self.base)])

    def test_nested_agent_and_chat_owner_boundaries(self):
        owner=self.owner();row=owner.create('A',request_id='a')['chat'];nested=Path(row['metadata']['slots']['artifacts']['path'])/'registry'
        with self.assertRaises(AgentStorageBlocked):AgentStorageOwner(nested)
        with self.assertRaises(AgentStorageBlocked):self.owner(nested)
        self.assertFalse(nested.exists())
        with AgentStorageOwner(self.base/'agents'):
            with self.assertRaises(AgentStorageBlocked):self.owner(self.base/'agents'/'chat-catalog')

    def test_renamed_catalog_and_removed_lease_refuse_ownership(self):
        owner=self.owner();owner.create('A',request_id='a');owner.close();moved=self.base/'moved';self.root.rename(moved)
        with self.assertRaises(catalog.ChatCatalogBlocked):self.owner(moved)
        moved.rename(self.root);(self.root/'recording.guard').unlink()
        with self.assertRaises(FileNotFoundError):self.owner()
        self.assertFalse((self.root/'recording.guard').exists())

    def test_threaded_duplicate_creation_serializes_one_allocation(self):
        owner=self.owner()
        with ThreadPoolExecutor(max_workers=4) as pool:results=list(pool.map(lambda _:owner.create('A',request_id='one'),range(4)))
        self.assertEqual([r['decision'] for r in results].count('created'),1)
        self.assertEqual(owner.list_chats()['total'],1);self.assertEqual(len(read_jsonl_from(self.journal())[0]),2)

    def test_close_waits_for_bounded_creation_and_releases_lease(self):
        owner=self.owner();entered=threading.Event();release=threading.Event();calls=[]
        def check():
            calls.append(True)
            if len(calls)==2:entered.set();self.assertTrue(release.wait(3))
        with ThreadPoolExecutor(max_workers=2) as pool:
            work=pool.submit(owner.create,'A',request_id='a',check=check);self.assertTrue(entered.wait(3))
            close=pool.submit(owner.close);self.assertFalse(close.done());release.set();work.result(timeout=3);close.result(timeout=3)
        with self.assertRaises(catalog.ChatCatalogBlocked):owner.create('B',request_id='b')
        self.assertEqual(self.owner().list_chats()['total'],1)

    def test_cross_process_lease_and_restart_duplicate(self):
        import psutil
        owner=self.owner();first=owner.create('A',request_id='a')
        code="""import json,sys
from aurora_chat_catalog import ChatCatalog
try:
 with ChatCatalog(sys.argv[1],legacy_root=sys.argv[2]) as c:r=c.create('A',request_id='a');print(json.dumps(dict(decision=r['decision'])))
except OSError:print(json.dumps(dict(decision='lease_blocked')))
"""
        def child():
            p=subprocess.Popen([sys.executable,'-E','-X','utf8','-c',code,str(self.root),str(self.legacy)],cwd=Path(__file__).resolve().parents[1],stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self.children.append(p);record=dict(pid=p.pid,created=psutil.Process(p.pid).create_time());OWNED.append(record)
            out,err=p.communicate(timeout=8);record['exit_code']=p.returncode;self.assertEqual(p.returncode,0,err.decode());return json.loads(out)
        self.assertEqual(child()['decision'],'lease_blocked');owner.close()
        self.assertEqual(child()['decision'],'duplicate_terminal');self.assertEqual(self.owner().inspect(first['chat']['chat_id']),first['chat'])

    def test_redirecting_slot_refused_without_reading_target(self):
        owner=self.owner();row=owner.create('A',request_id='a')['chat'];owner.close();slot=Path(row['metadata']['slots']['history']['path']);slot.rmdir()
        try:slot.symlink_to(self.legacy,target_is_directory=True)
        except OSError as error:self.skipTest('Host symlink capability unavailable: '+str(error))
        with self.assertRaises(ValueError):self.owner()
        self.assertEqual((self.legacy/'original.txt').read_text(),'Untouched legacy history/settings')

    @unittest.skipUnless(os.name == 'nt', 'Windows junction coverage')
    def test_junction_history_slot_refused_without_touching_target(self):
        import _winapi
        owner = self.owner()
        row = owner.create('A',request_id='a')['chat']
        owner.close()
        slot = Path(row['metadata']['slots']['history']['path'])
        slot.rmdir()
        _winapi.CreateJunction(str(self.legacy),str(slot))
        try:
            with self.assertRaises(ValueError):
                self.owner()
            self.assertEqual((self.legacy/'original.txt').read_text(),'Untouched legacy history/settings')
            self.assertEqual([entry.name for entry in self.legacy.iterdir()],['original.txt'])
        finally:
            slot.rmdir()

    def test_abrupt_interruption_retains_partial_slots_without_replay(self):
        import psutil
        barrier=self.base/'child-prepared'
        code="""import sys,time
from pathlib import Path
from aurora_chat_catalog import ChatCatalog
calls=[]
def check():
 calls.append(True)
 if len(calls)==4:Path(sys.argv[3]).write_text('partial');time.sleep(30)
with ChatCatalog(sys.argv[1],legacy_root=sys.argv[2]) as owner:owner.create('Interrupted',request_id='interrupted',check=check)
"""
        p=subprocess.Popen([sys.executable,'-E','-X','utf8','-c',code,str(self.root),str(self.legacy),str(barrier)],cwd=Path(__file__).resolve().parents[1],stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.children.append(p);record=dict(pid=p.pid,created=psutil.Process(p.pid).create_time());OWNED.append(record)
        deadline=time.monotonic()+8
        while time.monotonic()<deadline and not barrier.exists() and p.poll() is None:time.sleep(.02)
        self.assertTrue(barrier.exists(),'child failed to reach owned interruption barrier')
        p.terminate();_,err=p.communicate(timeout=5);record['exit_code']=p.returncode;self.assertFalse(err,err)
        owner=self.owner();row=owner.list_chats()['entries'][0];path=self.root/row['chat_id']
        self.assertEqual(row['status'],'uncertain');self.assertIsNone(row['metadata'])
        before=sorted(p.name for p in path.iterdir());self.assertEqual(before,['history'])
        self.assertEqual(owner.create('Interrupted',request_id='interrupted')['decision'],'duplicate_uncertain')
        self.assertEqual(owner.create('Changed',request_id='interrupted')['decision'],'request_conflict')
        self.assertEqual(sorted(p.name for p in path.iterdir()),before)
        owner.create('Independent new Chat',request_id='new');self.assertEqual(owner.list_chats()['total'],2)

    def test_foreign_or_oversized_journal_cannot_be_silently_skipped(self):
        owner=self.owner();owner.create('A',request_id='a');owner.close();original=self.journal().read_bytes()
        rows=[json.loads(line) for line in original.splitlines()]
        for edit in ('foreign_client','false_receipt','oversized'):
            changed=deepcopy(rows)
            if edit=='foreign_client':changed[0]['client_id']='foreign'
            elif edit=='false_receipt':changed[1]['receipt']['runtime_activation']=True
            else:changed[0]['reason']='x'*(catalog.MAX_RECORD_BYTES+1)
            wire=b''.join(json.dumps(row).encode()+b'\n' for row in changed);self.journal().write_bytes(wire)
            with self.subTest(edit=edit),self.assertRaises(catalog.ChatCatalogBlocked):self.owner()
            self.assertEqual(self.journal().read_bytes(),wire)
        self.journal().write_bytes(original);self.assertEqual(self.owner().list_chats()['total'],1)

    def test_missing_metadata_before_receipt_stays_unconfirmed(self):
        owner=self.owner()
        def remove_after_publication():
            for path in self.root.glob('chat-*/'+catalog.CHAT_MARKER):path.unlink()
        with self.assertRaises(FileNotFoundError):owner.create('A',request_id='a',check=remove_after_publication)
        self.assertEqual(len(read_jsonl_from(self.journal())[0]),1)
        owner.close();self.assertEqual(self.owner().list_chats()['entries'][0]['status'],'uncertain')

    def test_partial_slots_without_metadata_must_still_be_ordinary_directories(self):
        owner=self.owner()
        with patch.object(owner._journal,'record_terminal',side_effect=OSError('interrupted')):
            with self.assertRaises(OSError):owner.create('A',request_id='partial')
        owner.close()
        marker,=self.root.glob('chat-*/'+catalog.CHAT_MARKER)
        marker.unlink()
        slot=marker.parent/'queue';slot.rmdir();slot.write_bytes(b'unchanged')
        from aurora_execution_history import HistoryError
        with self.assertRaises(HistoryError):self.owner()
        self.assertEqual(slot.read_bytes(),b'unchanged')
        slot.unlink();recovered=self.owner()
        self.assertEqual(recovered.create('A',request_id='partial')['decision'],'duplicate_uncertain')
        self.assertFalse(slot.exists())

    def test_listing_one_chat_still_checks_every_other_slot(self):
        owner=self.owner();owner.create('A',request_id='a')
        second=owner.create('B',request_id='b')['chat']
        directory=Path(second['metadata']['slots']['artifacts']['path'])
        self.assertEqual(directory.parent.parent,self.root)
        held=self.base/'held'
        directory.rename(held);directory.mkdir()
        with self.assertRaisesRegex(catalog.ChatCatalogBlocked,'slot ownership'):
            owner.list_chats(limit=1)
        self.assertTrue(held.is_dir());self.assertTrue(directory.is_dir())
        with self.assertRaisesRegex(catalog.ChatCatalogBlocked,'faulted'):owner.list_chats()

    def test_registry_marker_failure_does_not_adopt_or_erase_partial_root(self):
        with patch.object(catalog,'_publish_new',side_effect=OSError('marker publication failed')):
            with self.assertRaises(OSError):self.owner()
        before=set(p.name for p in self.root.iterdir())
        self.assertEqual(before,{'recording.guard'})
        with self.assertRaises(FileNotFoundError):self.owner()
        self.assertEqual(set(p.name for p in self.root.iterdir()),before)


if __name__=='__main__':unittest.main()
