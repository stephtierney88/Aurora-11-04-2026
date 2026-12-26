"""TR1a metadata/planning boundaries; this does not qualify a journal writer."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from aurora_transcript_catalog import (normalize_catalog, normalize_chunk_policy,
    normalize_compression_policy, compression_preview, chunk_preview, search_segments, utc_time)

ROOT=Path(__file__).resolve().parents[1]
NOW='2026-11-09T20:00:00Z'


def catalog():
    return dict(version=1,conversation_id='chat-demo',title='Demo workflow',
                description='Synthetic metadata, not an actual conversation archive.',keywords=['demo'],
                participants=['operator'],project_id='example',segments=[
        dict(segment_id='segment-a',ordinal=1,start_seq=1,end_seq=500,event_count=500,
             title='Screenshot calibration',description='Coordinate origins and crop alignment.',keywords=['capture','DPI'],
             participants=['fixture-model'],time_start='2026-11-01T12:00:00-08:00',time_end='2026-11-01T12:30:00-08:00',
             sealed_at='2026-11-01T21:00:00Z',uncompressed_bytes=1048576,codec='none',
             sha256='a'*64,storage_state='present',coverage='complete'),
        dict(segment_id='segment-b',ordinal=2,start_seq=501,end_seq=900,event_count=400,
             title='Goal revisions',description='Manual goals and completed objectives.',keywords=['goals'],
             time_start='2026-11-02T20:00:00Z',time_end='2026-11-02T20:30:00Z',
             sealed_at='2026-11-02T21:00:00Z',uncompressed_bytes=819200,codec='gzip',
             sha256='b'*64,storage_state='present',coverage='partial'),
        dict(segment_id='segment-c',ordinal=3,start_seq=901,end_seq=920,event_count=20,
             title='Current work',description='',keywords=[],
             time_start='2026-11-09T19:00:00Z',time_end='2026-11-09T19:30:00Z',
             sealed_at=None,uncompressed_bytes=20480,codec='none',storage_state='present',coverage='unknown')])


class CatalogTests(unittest.TestCase):
    def test_serialization_and_normalization_preserve_original(self):
        value=catalog();before=copy.deepcopy(value)
        normalized=normalize_catalog(json.loads(json.dumps(value)))
        self.assertEqual(value,before)
        self.assertEqual(normalized['segments'][0]['time_start'],'2026-11-01T20:00:00+00:00')
        self.assertEqual(normalized,normalize_catalog(normalized))

    def test_identity_survives_rename_keywords_and_later_segments(self):
        value=catalog();first=search_segments(value)['hits'][0]['handle']
        value['title']='Renamed';value['keywords']=['updated'];value['segments'][0]['title']='Another title'
        self.assertEqual(search_segments(value)['hits'][0]['handle'],first)
        self.assertNotIn('of',str(first))

    def test_no_body_or_path_fields_accepted(self):
        for field in ('text','body','path','image_base64'):
            with self.subTest(field=field):
                value=catalog();value['segments'][0][field]='not opened'
                with self.assertRaises(ValueError):normalize_catalog(value)

    def test_rejects_bad_identity_order_overlap_and_count(self):
        for patch in ({'segment_id':'segment-a'},{'segment_id':'../escape'}, {'ordinal':1},
                      {'start_seq':400,'end_seq':799},{'event_count':399}):
            with self.subTest(patch=patch):
                value=catalog();value['segments'][1].update(patch)
                with self.assertRaises(ValueError):normalize_catalog(value)

    def test_active_only_last_and_never_compressed(self):
        for index,patch in ((0,{'sealed_at':None}),(2,{'codec':'gzip'})):
            value=catalog();value['segments'][index].update(patch)
            with self.assertRaises(ValueError):normalize_catalog(value)

    def test_rejects_invalid_times_and_unknown_enum(self):
        for patch in ({'time_start':'2026-11-01T20:00:00'}, {'time_end':'2026-10-01T00:00:00Z'},
                      {'sealed_at':'2026-10-01T00:00:00Z'},{'coverage':'probably'},
                      {'storage_state':'yes'},{'codec':'zip'},{'pending_writes':1}, {'sha256':'bad'}):
            with self.subTest(patch=patch):
                value=catalog();value['segments'][0].update(patch)
                with self.assertRaises(ValueError):normalize_catalog(value)

    def test_out_of_range_utc_timestamp_has_clear_validation_error(self):
        with self.assertRaises(ValueError):utc_time('9999-12-31T23:00:00-08:00')

    def test_rejects_unbounded_and_mistyped_metadata(self):
        for patch in ({'version':True},{'description':'x'*501},{'keywords':['x']*13},
                      {'participants':'someone'},{'segments':[{}]*4097}):
            with self.subTest(patch=patch):
                value=catalog();value.update(patch)
                with self.assertRaises(ValueError):normalize_catalog(value)

    def test_gaps_are_explicit_not_filled_or_renumbered(self):
        value=catalog();value['segments'].pop(1)
        result=search_segments(value)
        self.assertEqual(result['uncovered_sequence_ranges'],[dict(start_seq=501,end_seq=900)])
        self.assertEqual(result['hits'][1]['handle']['segment_id'],'segment-c')
        self.assertEqual(result['coverage'],'listed_segments_only')

    def test_utc_boundaries_and_literal_metadata_search(self):
        value=catalog()
        self.assertEqual(search_segments(value,'capture dpi')['total'],1)
        self.assertEqual(search_segments(value,'capture goals',match='any')['total'],2)
        self.assertEqual(search_segments(value,'coordinate origins',match='phrase')['total'],1)
        self.assertEqual(search_segments(value,'CAPTURE goals')['total'],0)
        self.assertEqual(search_segments(value,'fixture-model')['total'],1)
        self.assertEqual(search_segments(value,'operator')['total'],3)
        self.assertEqual(search_segments(value,'*')['total'],0)
        self.assertEqual(search_segments(value,'',start='2026-11-01T12:30:00-08:00',end='2026-11-02T12:00:00-08:00')['total'],1)
        self.assertEqual(search_segments(value,'',end='2026-11-01T20:00:00Z')['total'],0)

    def test_pagination_and_search_scope(self):
        first=search_segments(catalog(),'demo',limit=2)
        last=search_segments(catalog(),'demo',offset=first['next_offset'],limit=2)
        self.assertEqual(first['total'],3);self.assertIsNone(last['next_offset'])
        self.assertEqual(len(last['hits']),1)
        self.assertFalse(first['body_searched']);self.assertFalse(first['archive_opened'])
        self.assertEqual(first['hits'][0]['matched_fields'],['conversation_title','conversation_keywords'])
        self.assertEqual(first['evidence'],'manifest_declarations_only')
        self.assertEqual(first['hits'][0]['conversation_title'],'Demo workflow')
        self.assertEqual(first['hits'][0]['sealed_at'],'2026-11-01T21:00:00+00:00')

    def test_rejects_bad_search_options(self):
        for options in ({'match':'regex'},{'start':'2026-11-01'}, {'offset':True}, {'limit':101},
                        {'start':NOW,'end':NOW}):
            with self.subTest(options=options),self.assertRaises(ValueError):search_segments(catalog(),**options)


class PlanningTests(unittest.TestCase):
    def test_compression_is_off_by_default_and_never_execution_ready(self):
        result=compression_preview(catalog(),now=NOW)
        self.assertEqual(result['candidate_count'],0)
        self.assertTrue(all('policy_off' in row['reasons'] for row in result['segments']))
        self.assertFalse(result['execution_ready']);self.assertTrue(result['read_only'])

    def test_only_old_sealed_payload_selected_no_savings_guessed(self):
        result=compression_preview(catalog(),{'mode':'sealed_age'},now=NOW)
        self.assertEqual(result['candidate_count'],1)
        self.assertEqual(result['candidate_bytes'],1048576)
        self.assertIsNone(result['segments'][0]['estimated_savings_bytes'])
        self.assertIn('already_compressed',result['segments'][1]['reasons'])
        self.assertIn('active_segment',result['segments'][2]['reasons'])

    def test_age_uses_seal_time_not_event_time(self):
        value=catalog();value['segments'][0]['sealed_at']='2026-11-08T20:00:00Z'
        self.assertFalse(compression_preview(value,{'mode':'sealed_age'},now=NOW)['segments'][0]['candidate'])
        self.assertTrue(compression_preview(value,{'mode':'on_seal'},now=NOW)['segments'][0]['candidate'])

    def test_exact_age_boundary_and_future_clock(self):
        value=catalog();value['segments'][0]['sealed_at']='2026-11-02T20:00:00Z'
        self.assertTrue(compression_preview(value,{'mode':'sealed_age'},now=NOW)['segments'][0]['candidate'])
        value['segments'][0]['sealed_at']='2026-11-10T20:00:00Z'
        self.assertIn('future_seal_time',compression_preview(value,{'mode':'on_seal'},now=NOW)['segments'][0]['reasons'])

    def test_unknown_missing_corrupt_pending_or_small_hold(self):
        for patch,reason in (({'storage_state':'missing'},'storage_missing'),({'storage_state':'corrupt'},'storage_corrupt'),
                             ({'storage_state':'unknown'},'storage_unknown'),({'sha256':''},'digest_unknown'),
                             ({'pending_writes':True},'pending_writes'),({'uncompressed_bytes':100},'below_minimum_size')):
            with self.subTest(reason=reason):
                value=catalog();value['segments'][0].update(patch)
                row=compression_preview(value,{'mode':'on_seal'},now=NOW)['segments'][0]
                self.assertFalse(row['candidate']);self.assertIn(reason,row['reasons'])

    def test_chunk_soft_boundary_and_hard_limit(self):
        active=dict(event_count=10,uncompressed_bytes=1900,opened_at='2026-11-09T19:00:00Z')
        policy=dict(target_bytes=2000,hard_bytes=3000)
        base=dict(policy=policy,next_event_bytes=200,now=NOW)
        result=chunk_preview(active,at_turn_boundary=False,**base)
        self.assertEqual(result['reason'],'await_next_turn_boundary')
        result=chunk_preview(active,at_turn_boundary=True,**base)
        self.assertEqual(result['decision'],'seal_before_next_event');self.assertFalse(result['splits_event'])
        result=chunk_preview(active,policy,next_event_bytes=1200,at_turn_boundary=False,now=NOW)
        self.assertEqual(result['reason'],'hard_limit');self.assertTrue(result['cross_segment_turn_links_required'])

    def test_single_event_cannot_be_split_and_empty_segment_not_sealed(self):
        active=dict(event_count=0,uncompressed_bytes=0,opened_at='2026-11-01T00:00:00Z')
        result=chunk_preview(active,next_event_bytes=10,at_turn_boundary=True,now=NOW)
        self.assertEqual(result['decision'],'keep')
        result=chunk_preview(active,next_event_bytes=9*1024*1024,at_turn_boundary=True,now=NOW)
        self.assertEqual(result['decision'],'oversized_event');self.assertFalse(result['splits_event'])

    def test_event_count_and_day_boundary(self):
        active=dict(event_count=1000,uncompressed_bytes=100,opened_at='2026-11-09T19:00:00Z')
        result=chunk_preview(active,next_event_bytes=1,at_turn_boundary=True,now=NOW)
        self.assertEqual(result['decision'],'seal_before_next_event')
        active['event_count']=1;active['opened_at']='2026-11-08T20:00:00Z'
        self.assertEqual(chunk_preview(active,next_event_bytes=1,at_turn_boundary=True,now=NOW)['decision'],'seal_before_next_event')

    def test_invalid_policy_and_unknown_fields_rejected(self):
        for value in ({'mode':'auto'},{'min_bytes':-1},{'level':10},{'age_days':True},{'codec':'zstd'},{'delete_originals':True}):
            with self.subTest(value=value),self.assertRaises(ValueError):normalize_compression_policy(value)
        for value in ({'target_bytes':9,'hard_bytes':8},{'hard_events':0},{'max_open_hours':False}):
            with self.subTest(value=value),self.assertRaises(ValueError):normalize_chunk_policy(value)

    def test_invalid_active_state_rejected(self):
        for active in (dict(event_count=0,uncompressed_bytes=1,opened_at=NOW),
                       dict(event_count=1,uncompressed_bytes=1,opened_at='2026-11-10T00:00:00Z')):
            with self.subTest(active=active),self.assertRaises(ValueError):
                chunk_preview(active,next_event_bytes=1,at_turn_boundary=True,now=NOW)

    def test_cli_only_reads_explicit_manifest_and_leaves_it_unchanged(self):
        with tempfile.TemporaryDirectory(dir=ROOT,prefix='.aurora-transcript-plan-test-') as directory:
            path=Path(directory)/'metadata.json';path.write_text(json.dumps(catalog()),encoding='utf-8');before=path.read_bytes()
            command=[sys.executable,str(ROOT/'tools/preview_transcript_archive.py'),str(path),'--now',NOW]
            result=subprocess.run([*command,'--mode','sealed_age','--limit','1'],capture_output=True,text=True,timeout=15,
                                  creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self.assertEqual(result.returncode,0,result.stderr)
            value=json.loads(result.stdout);self.assertEqual(value['candidate_count'],1);self.assertEqual(value['next_offset'],1)
            self.assertEqual(path.read_bytes(),before);self.assertEqual(list(Path(directory).iterdir()),[path])
            result=subprocess.run([*command,'--query','goals'],capture_output=True,text=True,timeout=15,
                                  creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self.assertEqual(result.returncode,0,result.stderr);self.assertEqual(json.loads(result.stdout)['total'],1)
            result=subprocess.run([*command,'--start',NOW],capture_output=True,text=True,timeout=15,
                                  creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self.assertEqual(result.returncode,2);self.assertEqual(path.read_bytes(),before)
        self.assertFalse(Path(directory).exists())


if __name__=='__main__':unittest.main()
