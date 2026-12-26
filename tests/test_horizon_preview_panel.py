"""Receipt and display contracts without importing the live runtime or starting Tk."""
import copy
import unittest

from aurora_goal_store import MEMORY_RESULT_SCHEMA
from aurora_horizon_identity import HORIZON_FIELDS
from aurora_horizon_preview import build_horizon_refresh_preview
from aurora_horizon_preview_panel import preview_receipt, comparison_text, entry_detail_text, observed_state_signature, COMMAND


def sample(offset=0, limit=50):
    stores={f:[] for f in HORIZON_FIELDS.values()}
    stores[HORIZON_FIELDS['immediate']]=['unknown '+('x'*1100)]
    projection={'candidates':{f:[] for f in stores},'caps':{f:2 for f in stores},'omitted_by_cap':{f:0 for f in stores}}
    projection['candidates'][HORIZON_FIELDS['immediate']]=['incoming']
    page=build_horizon_refresh_preview(stores,None,projection,'sha256:'+'a'*64,effective_sync='preserve',recording='off',offset=offset,limit=limit)
    return dict(terminal=True,memory_command_results=[dict(command=COMMAND,schema_version=MEMORY_RESULT_SCHEMA,success=True,
        effect_status='unchanged',changed=False,readback=page)])


class HorizonPreviewPanelTests(unittest.TestCase):
    def test_real_service_readback_round_trip_and_isolation(self):
        receipt=sample();p=preview_receipt(receipt,'all',0);p['entries'][0]['text']='edit local'
        self.assertNotEqual(receipt['memory_command_results'][0]['readback']['entries'][0]['text'],'edit local')

    def test_exact_terminal_single_typed_result_required(self):
        for field,value in [('terminal',None),('terminal',False),('memory_command_results',[]),('memory_command_results',{} )]:
            receipt=sample();receipt[field]=value
            with self.subTest(field=field,value=value),self.assertRaises(ValueError):preview_receipt(receipt,'all',0)
        receipt=sample();receipt['memory_command_results']*=2
        with self.assertRaises(ValueError):preview_receipt(receipt,'all',0)

    def test_failed_cancelled_or_mutating_receipt_is_not_a_preview(self):
        for key,value in [('success',False),('changed',True),('schema_version','old'),('effect_status','not_started')]:
            receipt=sample();receipt['memory_command_results'][0][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):preview_receipt(receipt,'all',0)

    def test_page_scope_and_omissions_match_request(self):
        receipt=sample(1,1);page=preview_receipt(receipt,'all',1,1)
        self.assertEqual((page['omitted_before'],page['omitted_after']),(1,0))
        for args in [('all',0,1),('immediate',1,1),('all',1,50)]:
            with self.subTest(args=args),self.assertRaises(ValueError):preview_receipt(receipt,*args)

    def test_malformed_source_bounds_counts_and_modes_reject(self):
        for key,value in [('source_version','a'*64),('snapshot_version','bad'),('total',99),('entries',[]),
                          ('omitted_before',True),('apply_supported',True),('effective_sync','selective')]:
            receipt=sample();receipt['memory_command_results'][0]['readback'][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):preview_receipt(receipt,'all',0)

    def test_unbounded_or_inconsistent_text_rejects(self):
        for key,value in [('text','x'*1001),('text_chars',2),('text_truncated',False),('classification','guessed'),('freshness','verified')]:
            receipt=sample();receipt['memory_command_results'][0]['readback']['entries'][0][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):preview_receipt(receipt,'all',0)

    def test_summary_discloses_unknown_cap_and_source_without_apply_claim(self):
        text=comparison_text(preview_receipt(sample(),'all',0))
        for phrase in ['preserve','recording: off','Hypothetical','unknown writers 1','omitted by cap','not identity','not an apply authorization','sha256:']:
            self.assertIn(phrase,text)

    def test_preservation_review_is_visible_without_implying_apply(self):
        text=comparison_text(preview_receipt(sample(),'all',0))
        self.assertIn('Retained rows lack aligned entry identities',text)
        self.assertIn('no detected structural conflict; still requires explicit review',text)

    def test_older_receipt_remains_valid_and_missing_policy_is_explicit(self):
        receipt=sample();receipt['memory_command_results'][0]['readback'].pop('preservation_review')
        page=preview_receipt(receipt,'all',0)
        self.assertIn('unavailable in this older receipt',comparison_text(page))

    def test_malformed_policy_never_claims_ready(self):
        for key,value in [('status','ready'),('review_required',False),('reasons',['unknown-code']),('reasons',[[]]),('reasons',['cap_overflow','cap_overflow'])]:
            receipt=sample();policy=receipt['memory_command_results'][0]['readback']['preservation_review']
            policy['horizons']['immediate'][key]=value
            with self.subTest(key=key,value=value),self.assertRaises(ValueError):preview_receipt(receipt,'all',0)
        for key,value in [('apply_supported',True),('horizons',{}),('schema_version','future')]:
            receipt=sample();receipt['memory_command_results'][0]['readback']['preservation_review'][key]=value
            with self.subTest(key=key,value=value),self.assertRaises(ValueError):preview_receipt(receipt,'all',0)

    def test_detail_leads_with_plan_and_keeps_all_evidence_and_omissions(self):
        row=preview_receipt(sample(),'all',0)['entries'][0]
        text=entry_detail_text(row)
        self.assertLess(text.index(row['text']),text.index('Entry ID:'))
        for phrase in ('shortened: True','Why:','Origin:','Freshness: unknown','Goal link:','Source relation:',row['text_sha256']):
            self.assertIn(phrase,text)

    def test_incoming_detail_is_not_claimed_as_an_existing_entry(self):
        row=preview_receipt(sample(),'all',0)['entries'][1];text=entry_detail_text(row)
        self.assertIn('not yet a retained entry',text)
        self.assertIn('Entry ID: none / unknown',text)
        self.assertLess(text.index(row['text']),text.index('Full-text digest:'))

    def test_observed_signature_ignores_timestamps_but_detects_partial_evidence_changes(self):
        state={'pinned_immediate_actions':['a'],'modes':{'horizon_sync':'legacy'},'settings':{'version':'v1'},
               'processes':{'runtime':{'pid':1,'running':True}},'exported_at':'old'}
        signature=observed_state_signature(state);state['exported_at']='new'
        self.assertEqual(signature,observed_state_signature(state))
        for key,value in [('pinned_immediate_actions',['b']),('modes',{'horizon_sync':'preserve'}),
                          ('settings',{'version':'v2'}),('processes',{'runtime':{'pid':2,'running':True}})]:
            changed=copy.deepcopy(state);changed[key]=value
            with self.subTest(key=key):self.assertNotEqual(signature,observed_state_signature(changed))


if __name__=='__main__':unittest.main()
