"""Classification, omissions, immutable previews and real query-handler boundaries."""
import ast
import copy
import unittest
from unittest.mock import patch

from aurora_horizon_identity import HORIZON_FIELDS, HorizonIdentityLedger, parse_identity_arguments
from aurora_horizon_preview import build_horizon_refresh_preview, classify_horizon_content, TEXT_PREVIEW_CHARS
from aurora_horizon_provenance import make_write_evidence, updated_provenance
from aurora_command_contracts import validate_command_arguments, describe_command_contract
from aurora_goal_store import MEMORY_RESULT_SCHEMA
from aurora_runtime_work import WorkCancelled
import test_horizon_hierarchy_publication as fixture

FIELD=HORIZON_FIELDS['immediate']
SOURCE='sha256:'+'a'*64


class RefreshPreviewTests(unittest.TestCase):
    def setUp(self):
        self.stores={f:[] for f in HORIZON_FIELDS.values()}
        self.stores[FIELD]=['derived','corrected','explicit','unknown','unrecorded']
        self.ledger=HorizonIdentityLedger(self.stores)
        self.derived=make_write_evidence('hierarchy','hierarchy_sync',source_id='hierarchical_tasks',source_version=SOURCE)
        self.explicit=make_write_evidence('explicit','replace',actor='operator')
        rows=self.ledger.rows[FIELD]
        for row,event in zip(rows,[self.derived,self.derived,self.explicit,None,self.derived]):
            if event:row['provenance']=updated_provenance(None,event,content_changed=True,created=True)
        rows[1]['provenance']=updated_provenance(rows[1]['provenance'],make_write_evidence('explicit','edit'),content_changed=True)
        rows[4]['provenance']=updated_provenance(rows[4]['provenance'],None,content_changed=True)
        self.ledger.schema='aurora_horizon_identity_v2'
        self.projection={'candidates':{f:[] for f in HORIZON_FIELDS.values()},
                         'caps':{f:2 for f in HORIZON_FIELDS.values()},'omitted_by_cap':{f:0 for f in HORIZON_FIELDS.values()}}
        self.projection['candidates'][FIELD]=['corrected','incoming']

    def preview(self,**kwargs):
        return build_horizon_refresh_preview(self.stores,self.ledger,self.projection,SOURCE,
            effective_sync=kwargs.pop('effective_sync','legacy'),recording=kwargs.pop('recording','record'),**kwargs)

    def test_classifies_current_writer_and_keeps_origin_independent(self):
        rows=self.preview()['entries'][:5]
        self.assertEqual([r['classification'] for r in rows],['derived','explicit_correction','explicit_content','unknown','unknown'])
        self.assertEqual(rows[4]['origin_kind'],'hierarchy')
        self.assertEqual(rows[0]['source_relation'],'same_snapshot')
        self.assertTrue(all(r['freshness']=='unknown' for r in rows))

    def test_link_only_mutations_do_not_change_content_class(self):
        row=self.ledger.rows[FIELD][0]
        row['provenance']=updated_provenance(row['provenance'],make_write_evidence('explicit','link'),content_changed=False)
        self.assertEqual(classify_horizon_content(row)['classification'],'derived')

    def test_unknown_origin_but_known_content_writer_is_explicit_content(self):
        row={'provenance':updated_provenance(None,make_write_evidence('explicit','edit'),content_changed=True)}
        result=classify_horizon_content(row)
        self.assertEqual(result['classification'],'explicit_content');self.assertIsNone(result['origin_kind'])

    def test_invalid_provenance_never_becomes_a_known_writer(self):
        for value in [[], 'bad',{}, {'origin':None,'last_content_write':{'actor':'fake'},'last_mutation':None}]:
            with self.subTest(value=value):self.assertEqual(classify_horizon_content({'provenance':value})['classification'],'unknown')

    def test_keep_refresh_overlap_caps_are_explicit_and_not_executable(self):
        result=self.preview();summary=result['summaries']['immediate']
        self.assertEqual((summary['keep_candidates'],summary['refresh_candidates'],summary['incoming_candidates']),(4,1,2))
        self.assertEqual(summary['equal_text_overlap_pairs'],1);self.assertEqual(summary['cap_overflow'],4)
        self.assertFalse(summary['overlap_is_identity']);self.assertFalse(result['apply_supported'])
        self.assertEqual((summary['legacy_result_count'],summary['preserve_result_count']),(2,5))

    def test_preserve_and_recording_off_change_only_context_of_comparison(self):
        before=copy.deepcopy(self.stores),self.ledger.export()
        result=self.preview(effective_sync='preserve',recording='off')
        self.assertEqual(result['summaries']['immediate']['effective_result_count'],5)
        self.assertEqual(result['entries'][0]['classification'],'derived')
        self.assertEqual((self.stores,self.ledger.export()),before)

    def test_out_of_sync_metadata_is_not_repaired_or_reused_by_preview(self):
        before=self.ledger.export();self.stores[FIELD][1]='unobserved direct edit'
        result=self.preview();rows=[r for r in result['entries'] if r['kind']=='current']
        self.assertTrue(all(r['classification']=='unknown' and r['entry_id'] is None for r in rows))
        self.assertEqual(result['summaries']['immediate']['metadata_status'],'out_of_sync')
        self.assertEqual(self.ledger.export(),before)

    def test_no_ledger_preview_never_creates_synthetic_ids(self):
        with patch('aurora_horizon_identity.uuid.uuid4',side_effect=AssertionError('no IDs during preview')):
            result=build_horizon_refresh_preview(self.stores,None,self.projection,SOURCE,effective_sync='legacy',recording='off')
        self.assertTrue(all(r['entry_id'] is None for r in result['entries']))
        self.assertEqual(result['summaries']['immediate']['metadata_status'],'unavailable')

    def test_page_and_text_bounds_disclose_omissions(self):
        self.stores[FIELD][0]='x'*(TEXT_PREVIEW_CHARS+10)
        self.projection['omitted_by_cap'][FIELD]=9
        result=self.preview(view='immediate',offset=0,limit=1)
        self.assertEqual(result['total'],7);self.assertEqual(result['omitted_after'],6)
        row=result['entries'][0];self.assertEqual(len(row['text']),TEXT_PREVIEW_CHARS)
        self.assertTrue(row['text_truncated']);self.assertEqual(row['text_chars'],TEXT_PREVIEW_CHARS+10)
        self.assertEqual(result['summaries']['immediate']['incoming_omitted_by_cap'],9)
        self.assertEqual(self.preview(offset=100)['entries'],[])

    def test_fingerprint_changes_with_state_source_epoch_policy_or_caps(self):
        old=self.preview()['snapshot_version'];self.assertEqual(old,self.preview()['snapshot_version'])
        self.assertNotEqual(old,self.preview(effective_sync='preserve')['snapshot_version'])
        self.ledger.epoch='b'*32;self.assertNotEqual(old,self.preview()['snapshot_version'])
        new=self.preview()['snapshot_version'];self.projection['caps'][FIELD]=3
        self.assertNotEqual(new,self.preview()['snapshot_version'])

    def test_missing_incoming_source_is_uncertain_not_goal_completion(self):
        self.projection['candidates'][FIELD]=[]
        self.assertTrue(self.preview()['summaries']['immediate']['removed_source_uncertain'])

    def test_command_contract_rejects_goals_apply_bad_pages_and_extra_args(self):
        for args in [[],['immediate','0','1']]:validate_command_arguments('PREVIEW_HORIZON_REFRESH',args)
        for args in [['goals'],['apply'],['all','-1'],['all','0','201'],['all','0','1','apply']]:
            with self.subTest(args=args),self.assertRaises(ValueError):validate_command_arguments('PREVIEW_HORIZON_REFRESH',args)
        self.assertEqual(describe_command_contract('PREVIEW_HORIZON_REFRESH')['parameter_validation'],'pre_dispatch')


class RuntimeRefreshPreviewTests(unittest.TestCase):
    def setUp(self):
        base=fixture.HierarchyPublicationTests();base.setUp();self.base=base;self.s=base.s;self.results=[]
        self.s.update(build_horizon_refresh_preview=build_horizon_refresh_preview,
            parse_identity_arguments=parse_identity_arguments,MEMORY_RESULT_SCHEMA=MEMORY_RESULT_SCHEMA,
            WorkCancelled=WorkCancelled,set_runtime_value=lambda key,value:self.results.append(value),display_message=lambda *a:None)
        exec(compile(ast.Module(body=[fixture.FUNCTIONS['preview_horizon_refresh_command']],type_ignores=[]),'aurora2.py','exec'),self.s)

    def test_real_handler_is_read_only_including_lazy_metadata_and_bad_syntax(self):
        before=self.base.snapshot()
        result=self.s['preview_horizon_refresh_command']([],False)
        self.assertTrue(result['success'],result);self.assertFalse(result['changed'])
        self.assertEqual(self.base.snapshot(),before);self.assertFalse(hasattr(self.base.state,'horizon_identity'))
        self.assertFalse(self.s['preview_horizon_refresh_command'](['goals'],True)['success'])
        self.assertEqual(self.base.snapshot(),before)

    def test_cancel_does_not_publish_a_successful_readback(self):
        before=self.base.snapshot()
        with self.base.work.scope():
            self.base.work.cancel('fixture')
            result=self.s['preview_horizon_refresh_command']([],True)
        self.assertFalse(result['success']);self.assertTrue(result['cancelled']);self.assertNotIn('readback',result)
        self.assertEqual(self.base.snapshot(),before)

    def test_shared_projection_matches_real_writer_without_preview_mutation(self):
        self.s['parse_hierarchical_tasks'](self.base.text())
        before=self.base.snapshot();preview=self.s['preview_horizon_refresh_command']([],False)['readback']
        self.assertEqual(self.base.snapshot(),before)
        self.s['sync_action_horizons_from_hierarchical_tasks']()
        for horizon,field in HORIZON_FIELDS.items():
            incoming=[r['text'] for r in preview['entries'] if r['kind']=='incoming' and r['horizon']==horizon]
            self.assertEqual(self.base.stores[field],incoming)


if __name__=='__main__':unittest.main()
