import copy
import json
from pathlib import Path
import tempfile
import unittest

from aurora_transcript_store import TranscriptStore
from aurora_transcript_runtime import TranscriptRecorder
from aurora_transcript_projection import readable_result, compact_utc_range


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='.aurora-projection-', dir=Path(__file__).resolve().parents[1])
        self.addCleanup(self.temp.cleanup)
        self.store = TranscriptStore(self.temp.name)
        self.recorder = TranscriptRecorder(self.store, 'full_text')
        self.before = [{'message_id':'m1', 'role':'assistant', 'content':'Before edit', 'model':'fixture-model', 'model_source':'requested'}]
        self.after = [{**self.before[0], 'content':'After edit', 'edited_by':'operator', 'edited_at':'2026-11-10T00:00:00Z'}]
        self.ticket = self.recorder.begin(self.before, self.after, 'edit', 'operator', {'task_id':'fixture'})

    def page(self):
        return dict(status='ok', **self.store.read(self.recorder.conversation_id))

    def test_unresolved_intent_and_baseline_never_imply_application(self):
        page=self.page();before=copy.deepcopy(page);text=readable_result(page)
        for expected in ('Partial recording coverage', 'not proof of original send', 'Outcome not in this page', 'Sent: unknown', 'fixture-model (requested)', 'Before edit', 'After edit', 'Edited by: operator'):
            self.assertIn(expected,text)
        self.assertEqual(page,before)

    def test_applied_matches_exact_ticket_and_retains_revision_content(self):
        self.recorder.finish(self.ticket, True);page=self.page();text=readable_result(page)
        self.assertIn('Recorded applied at event 3',text)
        self.assertIn('Revision candidate — before',text);self.assertIn('Revision candidate — after',text)
        page['events'][-1]['payload']['intent_event_id']='wrong'
        self.assertIn('Outcome does not match',readable_result(page))

    def test_aborted_and_missing_intent_have_explicit_scopes(self):
        self.recorder.finish(self.ticket,False);page=self.page()
        self.assertIn('Recorded aborted',readable_result(page))
        page['events']=page['events'][-1:]
        text=readable_result(page)
        self.assertIn('may be on another page',text);self.assertNotIn('Before edit',text)

    def test_same_operation_different_conversation_or_earlier_outcome_not_matched(self):
        self.recorder.finish(self.ticket,True)
        for key,value in [('conversation_id','foreign'),('seq',0)]:
            page=self.page();page['events'][-1][key]=value
            self.assertIn('Outcome does not match',readable_result(page))

    def test_duplicate_outcomes_are_uncertain(self):
        self.recorder.finish(self.ticket,True);page=self.page();page['events'].append(copy.deepcopy(page['events'][-1]))
        self.assertIn('Conflicting or repeated outcome',readable_result(page))

    def test_removal_keeps_old_text_without_claiming_deleted_until_receipt(self):
        recorder=TranscriptRecorder(self.store,'full_text');ticket=recorder.begin(self.before,[],'delete','operator',{})
        recorder.finish(ticket,True);page=self.store.read(recorder.conversation_id);text=readable_result(page)
        self.assertIn('Removal candidate — prior recorded text',text);self.assertIn('Before edit',text)
        self.assertIn('Recorded applied',text)

    def test_metadata_does_not_invent_body_or_time(self):
        recorder=TranscriptRecorder(self.store,'metadata');recorder.baseline(self.before)
        text=readable_result(self.store.read(recorder.conversation_id))
        self.assertIn('Body not recorded',text);self.assertNotIn('Before edit',text)
        self.assertIn('Sent: unknown',text)

    def test_reference_payload_and_saved_evidence_preserve_freshness_distinction(self):
        page=self.page();preview={'status':'preview','payload':{'events':page['events']}}
        self.assertIn('Before edit',readable_result(preview))
        saved={'status':'verified','source_revalidated':False,'record':{'payload':preview['payload']}}
        self.assertIn('current source availability/freshness was not revalidated',readable_result(saved))
        self.assertIn('Before edit',readable_result(saved))

    def test_unknown_schema_and_suppressed_append_are_readable(self):
        self.recorder.append('future_kind',['retained unknown data'])
        self.recorder.append('append_suppressed',{'entry':self.before[0],'reason':'disabled'})
        self.recorder.append('mutation_intent',{'edited':[None]})
        text=readable_result(self.page())
        self.assertIn('retained unknown data',text);self.assertIn('Not admitted to active context',text)
        self.assertIn('Unrecognized payload structure',text)

    def test_compact_dates_are_utc_and_detail_dates_remain_exact(self):
        start='2026-11-09T16:00:00.123-08:00';end='2026-11-10T00:00:09.456Z'
        self.assertEqual(compact_utc_range(start,end),'2026-11-10 00:00:00 → 00:00:09')
        self.assertEqual(compact_utc_range(None,'bad'),'unknown → bad')
        text=readable_result({'handle':{},'time_start':start,'time_end':end})
        self.assertIn(start,text);self.assertIn(end,text);self.assertIn('METADATA ONLY',text)


if __name__=='__main__':unittest.main()
