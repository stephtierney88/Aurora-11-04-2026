"""GUI selections and exact historical receipts never become source authority."""
import copy
import unittest

import test_horizon_preservation_draft as fixture
from aurora_goal_store import MEMORY_RESULT_SCHEMA
from aurora_horizon_draft_selection import HorizonDraftChoices, draft_receipt
from aurora_horizon_draft_commands import COMMAND, preservation_draft_view
from aurora_horizon_preview_panel import preview_receipt


def receipt(page, command=COMMAND):
    return dict(terminal=True, memory_command_results=[dict(command=command,
        schema_version=MEMORY_RESULT_SCHEMA, success=True, changed=False,
        effect_status='unchanged', readback=page)])


class DraftSelectionTests(unittest.TestCase):
    def setUp(self):
        self.base=fixture.PreservationDraftTests();self.base.setUp()
        self.reset()

    def reset(self):
        page=self.base.base.preview(view='immediate',limit=200)
        self.choices=HorizonDraftChoices(preview_receipt(receipt(page,'PREVIEW_HORIZON_REFRESH'),'immediate',0,200))

    def choose(self):
        self.choices.choose(range(len(self.choices.rows)),True)
        self.choices.choose([0],False)
        return self.choices.manifest({'immediate'})

    def view(self,manifest,offset=0,limit=5):
        return preservation_draft_view(self.base.draft(manifest),offset=offset,limit=limit)

    def test_choices_start_unset_and_do_not_alias_input(self):
        self.assertEqual(self.choices.actions,[None]*3)
        with self.assertRaisesRegex(ValueError,'every row'):self.choices.manifest(set())
        self.assertEqual(self.choices.preview['entries'][0]['text'],'old derived plan')
        self.base.base.stores[fixture.FIELD][0]='later write'
        self.assertEqual(self.choices.rows[0]['text'],'old derived plan')

    def test_manifest_is_complete_identity_only_and_explicit(self):
        manifest=self.choose();self.assertEqual(manifest,self.base.selection())
        self.assertNotIn('text',str(manifest));self.assertEqual(self.choices.actions,['remove','retain','include'])
        manifest['horizons']['immediate']['current'].clear()
        self.assertEqual(len(self.choices.manifest({'immediate'})['horizons']['immediate']['current']),2)

    def test_invalid_selection_never_partially_applies(self):
        for indices,include in [([0,99],True),([False],True),([0],1),([-1],False)]:
            with self.subTest(indices=indices),self.assertRaises(ValueError):self.choices.choose(indices,include)
            self.assertEqual(self.choices.actions,[None]*3)

    def test_partial_scope_and_oversized_scope_reject(self):
        for key,value in [('offset',1),('omitted_before',1),('omitted_after',1),('total',201)]:
            page=copy.deepcopy(self.choices.preview);page[key]=value
            with self.subTest(key=key),self.assertRaisesRegex(ValueError,'Complete choices'):HorizonDraftChoices(page)

    def test_missing_alignment_ids_versions_and_review_reject(self):
        for key,value in [('entry_id',None),('entry_version','bad'),('metadata_status','unknown')]:
            page=copy.deepcopy(self.choices.preview);page['entries'][0][key]=value
            with self.subTest(key=key),self.assertRaisesRegex(ValueError,'No IDs were created'):HorizonDraftChoices(page)
        page=copy.deepcopy(self.choices.preview);page.pop('preservation_review')
        with self.assertRaises(ValueError):HorizonDraftChoices(page)

    def test_duplicate_current_or_incoming_index_rejects(self):
        page=copy.deepcopy(self.choices.preview);page['entries'][1]['entry_id']=page['entries'][0]['entry_id']
        with self.assertRaises(ValueError):HorizonDraftChoices(page)
        page=copy.deepcopy(self.choices.preview);page['entries'][-1]['candidate_index']=1
        with self.assertRaises(ValueError):HorizonDraftChoices(page)

    def test_missing_rows_never_imply_removal(self):
        page=copy.deepcopy(self.choices.preview);page['entries'].pop();page['total']-=1
        with self.assertRaisesRegex(ValueError,'Incomplete'):HorizonDraftChoices(page)

    def test_conflict_acknowledgement_is_exact_and_never_default(self):
        self.base.base.projection['caps'][fixture.FIELD]=1;self.reset()
        self.choices.choose(range(3),False)
        with self.assertRaisesRegex(ValueError,'acknowledge'):self.choices.manifest(set())
        result=self.choices.manifest({'immediate'})
        self.assertTrue(result['horizons']['immediate']['acknowledge'])
        with self.assertRaises(ValueError):self.choices.manifest({'other'})

    def test_exact_receipt_is_read_only_and_independently_copied(self):
        manifest=self.choose();page=self.view(manifest)
        got=draft_receipt(receipt(page),self.choices,manifest,0,5)
        self.assertEqual(got,page);got['entries'].clear();self.assertEqual(len(page['entries']),2)

    def test_paging_binds_digest_both_directions(self):
        manifest=self.choose();first=self.view(manifest,0,1);second=self.view(manifest,1,1)
        self.assertEqual(first['draft_digest'],second['draft_digest'])
        draft_receipt(receipt(second),self.choices,manifest,1,1,first['draft_digest'])
        draft_receipt(receipt(first),self.choices,manifest,0,1,second['draft_digest'])
        with self.assertRaises(ValueError):draft_receipt(receipt(first),self.choices,manifest,0,1,'f'*64)

    def test_malformed_or_failed_receipt_rejected(self):
        manifest=self.choose();good=receipt(self.view(manifest))
        for mutate in [lambda x:x.update(terminal=False),lambda x:x.update(memory_command_results=[]),
                lambda x:x['memory_command_results'].append(copy.deepcopy(x['memory_command_results'][0])),
                lambda x:x['memory_command_results'][0].update(success=False),
                lambda x:x['memory_command_results'][0].update(changed=True)]:
            bad=copy.deepcopy(good);mutate(bad)
            with self.assertRaises(ValueError):draft_receipt(bad,self.choices,manifest,0,5)

    def test_changed_source_policy_count_and_row_rejected(self):
        manifest=self.choose();good=self.view(manifest)
        for change in [dict(source_version='sha256:'+'f'*64),dict(snapshot_version='f'*64),dict(recording='off'),
                dict(apply_supported=True),dict(total=99),dict(shortened_entries=1),dict(limit=True)]:
            bad=copy.deepcopy(good);bad.update(change)
            with self.subTest(change=change),self.assertRaises(ValueError):draft_receipt(receipt(bad),self.choices,manifest,0,5)
        for key,value in [('entry_id','f'*32),('text','wrong'),('position',1),('text_chars',True),('revision',True),('text_sha256','f'*64)]:
            bad=copy.deepcopy(good);bad['entries'][0][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):draft_receipt(receipt(bad),self.choices,manifest,0,5)
        bad=copy.deepcopy(good);bad['summaries']['immediate']['retained']=True
        with self.assertRaises(ValueError):draft_receipt(receipt(bad),self.choices,manifest,0,5)
        bad=copy.deepcopy(good);bad['entries'][1]['candidate_index']=False
        with self.assertRaises(ValueError):draft_receipt(receipt(bad),self.choices,manifest,0,5)

    def test_changed_choices_during_wait_reject(self):
        manifest=self.choose();page=self.view(manifest);self.choices.choose([1],False)
        with self.assertRaisesRegex(ValueError,'Choices changed'):draft_receipt(receipt(page),self.choices,manifest,0,5)

    def test_long_text_and_duplicate_plans_keep_exact_distinct_identity(self):
        b=self.base.base;text='long identical plans '*100
        b.stores[fixture.FIELD]=[text,text]
        for row in b.ledger.rows[fixture.FIELD]:row['text']=text
        self.reset();self.choices.choose(range(3),True);self.choices.choose([2],False)
        manifest=self.choices.manifest({'immediate'});page=self.view(manifest)
        got=draft_receipt(receipt(page),self.choices,manifest,0,5)
        self.assertEqual(got['shortened_entries'],2)
        self.assertNotEqual(got['entries'][0]['entry_id'],got['entries'][1]['entry_id'])


if __name__=='__main__':unittest.main()
