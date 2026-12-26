"""Metadata-only navigation, without publication, ingestion or changed archive identities."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from aurora_transcript_catalog import normalize_catalog
from aurora_transcript_navigation import normalize_navigation, preview_navigation
from aurora_transcript_store import canonical, digest
from test_aurora_transcript_catalog import catalog

ROOT = Path(__file__).resolve().parents[1]


def selection(sid='segment-a', start=10, end=20):
    return dict(segment_id=sid, start_seq=start, end_seq=end)


def draft():
    return dict(version=1, conversation_id='chat-demo', chapters=[
        dict(chapter_id='chapter-1', title='Capture repair', description='Crop origins', keywords=['DPI'],
             created_at='2026-11-01T12:00:00-08:00', updated_at='2026-11-02T20:00:00Z',
             ranges=[selection(), selection('segment-b', 510, 520)]),
        dict(chapter_id='chapter-2', title='Goal revisions', ranges=[selection(start=15, end=30)])],
        collections=[dict(collection_id='collection-1', title='Debugging', chapter_ids=['chapter-1', 'chapter-2', 'missing-chapter'])])


class NavigationTests(unittest.TestCase):
    def test_detached_idempotent_normalization_and_utc(self):
        value=draft();before=copy.deepcopy(value);result=normalize_navigation(value)
        self.assertEqual(value,before);self.assertEqual(result,normalize_navigation(result))
        self.assertEqual(result['chapters'][0]['created_at'],'2026-11-01T20:00:00+00:00')
        self.assertIsNone(result['chapters'][1]['created_at'])
        result['chapters'][0]['keywords'].append('new');self.assertEqual(value,before)

    def test_rename_does_not_change_handles_or_catalog_hash(self):
        value=catalog();before=copy.deepcopy(value);version=digest(normalize_catalog(value));nav=draft()
        first=preview_navigation(value,nav);nav['chapters'][0]['title']='New label'
        nav['collections'][0]['title']='Renamed collection'
        second=preview_navigation(value,nav)
        self.assertEqual(first['hits'][0]['handle'],second['hits'][0]['handle'])
        self.assertEqual(first['hits'][0]['ranges'],second['hits'][0]['ranges'])
        self.assertNotEqual(first['draft_hash'],second['draft_hash'])
        self.assertEqual(digest(normalize_catalog(value)),version);self.assertEqual(value,before)

    def test_preview_performs_no_file_or_body_reads(self):
        with patch('builtins.open',side_effect=AssertionError('Unexpected I/O')), patch.object(Path,'open',side_effect=AssertionError('Unexpected I/O')):
            result=preview_navigation(catalog(),draft())
        self.assertFalse(result['body_searched']);self.assertFalse(result['published']);self.assertFalse(result['attached'])
        card=result['hits'][0]['ranges'][0]
        self.assertEqual(card['source_verification'],'not_performed');self.assertEqual(card['presence'],'not_checked')
        self.assertEqual(card['declared_coverage'],'complete')
        self.assertEqual(card['time_scope'],'containing segment, not exact selected events')

    def test_unknown_outside_active_and_partial_are_explicit(self):
        nav=draft();nav['chapters'][0]['ranges']=[selection('missing'),selection(start=501,end=510),
            selection('segment-c',901,905),selection('segment-b',510,520)]
        cards=preview_navigation(catalog(),nav)['hits'][0]['ranges']
        self.assertEqual([r['link_status'] for r in cards],['unregistered_segment','outside_segment','active_segment','catalogued_range'])
        self.assertEqual(cards[0]['declared_coverage'],'unknown');self.assertIsNone(cards[0]['time_start'])
        self.assertEqual(cards[3]['declared_coverage'],'partial')

    def test_bad_storage_is_reported_not_reverified(self):
        value=catalog();value['segments'][0]['storage_state']='corrupt'
        card=preview_navigation(value,draft())['hits'][0]['ranges'][0]
        self.assertEqual(card['declared_storage_state'],'corrupt');self.assertEqual(card['source_verification'],'not_performed')

    def test_literal_search_pagination_and_exact_id(self):
        value=catalog();nav=draft()
        self.assertEqual(preview_navigation(value,nav,query='capture DPI')['total'],1)
        self.assertEqual(preview_navigation(value,nav,query='capture goals',match='any')['total'],1)
        self.assertEqual(preview_navigation(value,nav,query='crop origins',match='phrase')['total'],1)
        self.assertEqual(preview_navigation(value,nav,query='capture OR goal')['total'],0)
        first=preview_navigation(value,nav,limit=1);self.assertEqual(first['next_offset'],1)
        self.assertEqual(preview_navigation(value,nav,offset=1,limit=1)['hits'][0]['handle']['chapter_id'],'chapter-2')
        self.assertEqual(preview_navigation(value,nav,item_id='chapter-2')['total'],1)
        self.assertEqual(preview_navigation(value,nav,item_id='missing')['total'],0)

    def test_backlink_relations_and_no_cross_segment_guessing(self):
        for start,end,expected in ((10,20,'exact_range'),(12,18,'contains_target'),(5,25,'within_target'),(18,25,'overlaps_target')):
            result=preview_navigation(catalog(),draft(),item_id='chapter-1',segment_id='segment-a',start_seq=start,end_seq=end)
            self.assertEqual(result['hits'][0]['backlinks'][0]['relation'],expected)
        self.assertEqual(preview_navigation(catalog(),draft(),segment_id='segment-a',start_seq=490,end_seq=500)['total'],0)
        self.assertEqual(preview_navigation(catalog(),draft(),segment_id='unknown')['total'],0)
        self.assertEqual(preview_navigation(catalog(),draft(),segment_id='segment-b')['total'],1)

    def test_collection_missing_members_and_direct_backlinks(self):
        result=preview_navigation(catalog(),draft(),kind='collections',segment_id='segment-a',start_seq=15,end_seq=18)
        card=result['hits'][0];self.assertEqual(card['backlink_count'],2)
        self.assertEqual(card['members'][2],dict(chapter_id='missing-chapter',status='missing_from_draft',range_count=None))
        self.assertNotIn('events',canonical(result))

    def test_many_collection_backlinks_are_counted_with_explicit_omissions(self):
        nav=draft();nav['chapters']=[dict(chapter_id=f'c{i}',title='Shared',ranges=[selection()]) for i in range(64)]
        nav['collections'][0]['chapter_ids']=[c['chapter_id'] for c in nav['chapters']]
        card=preview_navigation(catalog(),nav,kind='collections',segment_id='segment-a')['hits'][0]
        self.assertEqual((card['backlink_count'],len(card['backlinks']),card['backlinks_omitted']),(64,32,32))

    def test_rejects_ambiguous_or_recursive_membership(self):
        for change in ('duplicate_id','duplicate_range','overlap','duplicate_member','nested'):
            nav=draft()
            if change=='duplicate_id':nav['chapters'].append(copy.deepcopy(nav['chapters'][0]))
            if change=='duplicate_range':nav['chapters'][0]['ranges'].append(selection())
            if change=='overlap':nav['chapters'][0]['ranges'].append(selection(start=19,end=30))
            if change=='duplicate_member':nav['collections'][0]['chapter_ids'].append('chapter-1')
            if change=='nested':nav['collections'][0]['collections']=['collection-1']
            with self.subTest(change=change),self.assertRaises(ValueError):normalize_navigation(nav)

    def test_rejects_unsupported_body_path_and_bad_types_dates_ranges(self):
        changes=[('body','secret'),('path','../elsewhere'),('image_base64','data'),('chapter_id','../escape'),
                 ('title','x'*161),('ranges',[selection(start=True)]),('ranges',[selection(start=20,end=10)]),
                 ('created_at','2026-11-01'),('updated_at','2025-01-01T00:00:00Z')]
        for key,val in changes:
            nav=draft();nav['chapters'][0][key]=val
            with self.subTest(key=key,val=val),self.assertRaises(ValueError):normalize_navigation(nav)
        for changes in ({'version':True},{'chapters':None},{'chapters':[draft()['chapters'][0]]*65}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):normalize_navigation(dict(draft(),**changes))

    def test_query_bounds_and_cross_conversation_rejection(self):
        for options in ({'kind':'all'},{'match':'regex'},{'limit':26},{'offset':True},{'query':'x'*201},
                        {'start_seq':2},{'segment_id':'segment-a','start_seq':1}, {'item_id':'../x'}):
            with self.subTest(options=options),self.assertRaises(ValueError):preview_navigation(catalog(),draft(),**options)
        nav=draft();nav['conversation_id']='other'
        with self.assertRaises(ValueError):preview_navigation(catalog(),nav)

    def test_draft_byte_bound(self):
        nav=draft();nav['chapters']=[]
        for n in range(64):
            nav['chapters'].append(dict(chapter_id=f'c{n}',title='x'*160,description='語'*500,
                keywords=['y'*40]*12,ranges=[selection()]))
        with self.assertRaisesRegex(ValueError,'96 KiB'):normalize_navigation(nav)

    def test_cli_preview_and_legacy_planner_leave_inputs_unchanged(self):
        with tempfile.TemporaryDirectory(prefix='.aurora-nav-unit-',dir=ROOT) as tmp:
            directory=Path(tmp);manifest=directory/'catalog.json';nav=directory/'draft.json'
            manifest.write_text(json.dumps(catalog()),encoding='utf-8');nav.write_text(json.dumps(draft()),encoding='utf-8')
            before={p.name:p.read_bytes() for p in directory.iterdir()}
            base=[sys.executable,'-X','utf8',str(ROOT/'tools/preview_transcript_archive.py'),str(manifest)]
            for args in ([],['--query','capture'],['--navigation-draft',str(nav),'--kind','collections','--segment-id','segment-a']):
                result=subprocess.run(base+args,capture_output=True,text=True,timeout=15)
                self.assertEqual(result.returncode,0,result.stderr);payload=json.loads(result.stdout)
                if args and args[0]=='--navigation-draft':
                    self.assertEqual(payload['total'],1);self.assertFalse(payload['published'])
            rejected=subprocess.run(base+['--segment-id','segment-a'],capture_output=True,text=True,timeout=15)
            self.assertEqual(rejected.returncode,2)
            self.assertEqual(before,{p.name:p.read_bytes() for p in directory.iterdir()})
        self.assertFalse(directory.exists())


if __name__=='__main__':unittest.main()
