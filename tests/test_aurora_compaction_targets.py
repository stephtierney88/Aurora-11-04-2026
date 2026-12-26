import copy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from aurora_compaction_targets import normalize_targets,select_history,prepare_target,apply_target,selection_readback
from aurora_summary_context import SummaryWorkspace,history_version,parse_command,encode_command,reference_inventory,compacted_history


def row(number,text='ordinary',exemption='None',role='user',**extra):
    return dict(message_id=f'{number:032x}',role=role,content={'type':'text','text':text},Exemption=exemption,**extra)


class CompactionTargetTests(unittest.TestCase):
    def generated_summary(self):
        text,manifest=prepare_target(self.runtime,self.store,self.rows,{})
        original=self.store.create(text,'original',kind='history',entries=self.rows,provenance={'selection':manifest})
        source=self.store.create('Verified generated summary','summary',kind='summary',original_id=original['id'],
            provenance=dict(operation='AURORA_COMPACTION',requested_model='fixture',provider_model='fixture'))
        result=compacted_history([],source['text'],source['id'],original['id'],'fixture','fixture')[0]
        result['summary_origin']='aurora_compaction_v1'
        return result

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='aurora-target-unit-')
        self.addCleanup(self.temp.cleanup)
        self.store=SummaryWorkspace(Path(self.temp.name)/'context')
        self.runtime=SimpleNamespace(init_prompt='LOADED_INIT_ONLY',build_base_system_prompt=lambda **kwargs:'BASE_SYSTEM_ONLY')
        self.rows=[row(1,'INIT_HISTORY_ONLY','Init','system'),row(2,'rated',rating=100),row(3,'pin','Pinned'),
                   row(4,'important','Special'),row(5,'feedback','None','system'),row(6,'answer','None','assistant')]

    def test_default_reads_chat_with_protection_but_not_init_or_system_sources(self):
        text,m=prepare_target(self.runtime,self.store,self.rows,{})
        self.assertNotIn('INIT_HISTORY_ONLY',text); self.assertNotIn('LOADED_INIT_ONLY',text); self.assertNotIn('BASE_SYSTEM_ONLY',text)
        for text_part in ('rated','pin','important','feedback','answer'):self.assertIn(text_part,text)
        self.assertEqual(m['selected_protected'],2)
        self.assertEqual(m['replaceable_ids'],[self.rows[i]['message_id'] for i in (1,4,5)])
        self.assertFalse(self.store.root.exists())

    def test_legacy_profile_reads_init_rows(self):
        text,m=prepare_target(self.runtime,self.store,self.rows,{'profile':'legacy_history'})
        self.assertIn('INIT_HISTORY_ONLY',text); self.assertNotIn('LOADED_INIT_ONLY',text)
        self.assertNotIn(self.rows[0]['message_id'],m['replaceable_ids'])

    def test_include_loaded_init_and_generated_system_are_explicit_and_read_only(self):
        text,m=prepare_target(self.runtime,self.store,self.rows,dict(include_init=True,include_system_prompt=True))
        self.assertIn('LOADED_INIT_ONLY',text); self.assertIn('BASE_SYSTEM_ONLY',text)
        self.assertNotIn(self.rows[0]['message_id'],m['replaceable_ids'])
        self.assertEqual(len(m['extra_sources']),2)

    def test_roles_ids_and_tail_filters_intersect(self):
        options=dict(roles=['user'],include_protected=False,message_ids=[r['message_id'] for r in self.rows[1:]],last_messages=1)
        selected=select_history(self.rows,options)
        self.assertEqual(selected['selected_ids'],[self.rows[1]['message_id']])
        kept=select_history(self.rows,dict(keep_recent=2))
        self.assertEqual(kept['selected_ids'],[r['message_id'] for r in self.rows[1:4]])

    def test_partial_apply_preserves_unselected_and_protected_order(self):
        _,m=prepare_target(self.runtime,self.store,self.rows,dict(keep_recent=2))
        summary=row(99,'summary','Handoff','assistant')
        result=apply_target(self.rows,m,summary)
        self.assertEqual(result,[self.rows[0],self.rows[2],self.rows[3],summary,self.rows[4],self.rows[5]])

    def test_selected_protected_override_still_keeps_init_and_generated_memory(self):
        rows=self.rows+[row(7,'derived','PinnedInfo')]
        _,m=prepare_target(self.runtime,self.store,rows,dict(profile='legacy_history',replace_protected=True))
        result=apply_target(rows,m,row(99,'summary','Handoff'))
        self.assertEqual([r['message_id'] for r in result],[rows[0]['message_id'],rows[-1]['message_id'],f'{99:032x}'])

    def test_no_protected_replacement_without_explicit_override(self):
        selected=select_history(self.rows,dict(message_ids=[self.rows[2]['message_id']]))
        self.assertEqual(selected['replaceable_ids'],[])

    def test_managed_pinned_information_identity_is_accepted_and_retained(self):
        rows=self.rows+[dict(message_id='runtime:pinned-information',role='user',content='derived',Exemption='PinnedInfo')]
        selected=select_history(rows,dict(replace_protected=True))
        self.assertIn('runtime:pinned-information',selected['selected_ids'])
        self.assertNotIn('runtime:pinned-information',selected['replaceable_ids'])

    def test_source_only_does_not_expand_index_children(self):
        child=self.store.create('CHILD_CONTENT_MUST_NOT_BE_READ','Child')
        index=self.store.create('Purpose list:\n- [Child](aurora-context://'+child['id']+') — open if needed.','Index')
        text,m=prepare_target(self.runtime,self.store,self.rows,dict(include_history=False,source_ids=[index['id']]))
        self.assertIn(child['id'],text); self.assertNotIn('CHILD_CONTENT_MUST_NOT_BE_READ',text)
        self.assertEqual(m['selected_ids'],[]); self.assertEqual(m['extra_sources'][0]['source_id'],index['id'])

    def test_attached_sources_only_by_explicit_option_and_deduplicated(self):
        source=self.store.create('FILE_SENTINEL','File')
        self.store.mutate(dict(op='attach',source_id=source['id'],destination='pinned',expected_version=self.store.snapshot()['version']))
        text,_=prepare_target(self.runtime,self.store,self.rows,{})
        self.assertNotIn('FILE_SENTINEL',text)
        text,m=prepare_target(self.runtime,self.store,self.rows,dict(include_attached_sources=True,source_ids=[source['id']]))
        self.assertEqual(text.count('FILE_SENTINEL'),1); self.assertEqual(len(m['extra_sources']),1)

    def test_stale_version_and_commit_race_refuse(self):
        _,m=prepare_target(self.runtime,self.store,self.rows,{})
        changed=self.rows+[row(88,'new')]
        with self.assertRaises(ValueError):select_history(changed,dict(expected_history_version=m['history_version']))
        with self.assertRaises(ValueError):apply_target(changed,m,row(99,'summary'))

    def test_missing_duplicate_unknown_fields_and_invalid_types_reject(self):
        for options in (dict(message_ids=['f'*32]),dict(message_ids=['a'*32,'a'*32]),dict(roles='user'),
                        dict(include_init='false'),dict(last_messages=True),dict(max_input_chars=0),
                        dict(include_history=False,keep_recent=1),dict(profile='unknown')):
            with self.subTest(options=options),self.assertRaises(ValueError):select_history(self.rows,options)
        command=encode_command('AURORA_COMPACTION',secret_unknown=True)
        with self.assertRaises(ValueError):parse_command('AURORA_COMPACTION',[command.split('(',1)[1][:-1]])

    def test_empty_or_oversized_selections_fail_without_creating_files(self):
        for options in (dict(include_history=False),dict(max_input_chars=5),dict(keep_recent=2000)):
            with self.assertRaises(ValueError):prepare_target(self.runtime,self.store,self.rows,options)
        self.assertFalse(self.store.root.exists())

    def test_previous_summaries_and_system_feedback_can_be_excluded(self):
        rows=self.rows+[row(77,'OLD_SUMMARY','Handoff',summary_source_id='a'*32)]
        text,_=prepare_target(self.runtime,self.store,rows,dict(include_previous_summaries=False,include_system_messages=False))
        self.assertNotIn('OLD_SUMMARY',text); self.assertNotIn('feedback',text)

    def test_reference_indexes_recognize_plain_and_markdown_uris_once(self):
        target='aurora-context://'+'a'*32
        refs=reference_inventory('[label]('+target+') — purpose\n'+target+' another purpose')
        self.assertEqual(refs['total'],2)
        self.assertTrue(all(r['source_id']=='a'*32 for r in refs['items']))
        self.assertTrue(all(not r['verified'] for r in refs['items']))

    def test_readback_bounds_large_selection_identity_lists(self):
        rows=[row(n,'x') for n in range(100)]
        _,m=prepare_target(self.runtime,self.store,rows,dict(message_ids=[r['message_id'] for r in rows]))
        result=selection_readback(m)
        self.assertEqual(result['selected_count'],100)
        self.assertEqual(len(result['options']['message_ids']),32)
        self.assertEqual(len(result['selected_ids_preview']),32)

    def test_supersession_is_opt_in_selected_and_originals_stay_readable(self):
        summary=self.generated_summary(); rows=self.rows+[summary]
        _,legacy=prepare_target(self.runtime,self.store,rows,{})
        self.assertNotIn(summary['message_id'],legacy['replaceable_ids'])
        _,manifest=prepare_target(self.runtime,self.store,rows,dict(summary_retention='supersede_selected_generated'))
        self.assertIn(summary['message_id'],manifest['replaceable_ids'])
        self.assertEqual(selection_readback(manifest)['supersession_count'],1)
        result=apply_target(rows,manifest,row(99,'replacement','Handoff'))
        self.assertNotIn(summary,result)
        self.assertEqual(self.store.read(summary['summary_source_id'])['text'],'Verified generated summary')
        self.assertEqual(self.store.read(summary['original_source_id'])['entries'],self.rows)
        _,unselected=prepare_target(self.runtime,self.store,rows,dict(summary_retention='supersede_selected_generated',keep_recent=1))
        self.assertEqual(unselected['supersession_candidates'],[])

    def test_edited_pinned_and_legacy_summaries_are_not_silently_superseded(self):
        base=self.generated_summary()
        variants=[dict(base,pinned=True),dict(base,important=True),dict(base,Exemption='Pinned'),
                  dict(base,pin_state_explicit=True),dict(base,edited_by='human'),dict(base,edited_at='now'),
                  dict(base,content={'type':'text','text':'changed'}),dict(base,summary_origin=''),
                  dict(base,model='someone-else')]
        for edited in variants:
            with self.subTest(edited=edited):
                _,manifest=prepare_target(self.runtime,self.store,self.rows+[edited],dict(summary_retention='supersede_selected_generated'))
                self.assertNotIn(edited['message_id'],manifest['replaceable_ids'])
                self.assertEqual(len(manifest['supersession_skipped']),1)

    def test_missing_archive_or_reference_origin_never_grants_supersession(self):
        summary=self.generated_summary()
        for key in ('summary_source_id','original_source_id'):
            broken=dict(summary,**{key:'f'*32})
            _,manifest=prepare_target(self.runtime,self.store,self.rows+[broken],dict(summary_retention='supersede_selected_generated'))
            self.assertNotIn(summary['message_id'],manifest['replaceable_ids'])
        source=self.store.create('Reference only','reference',kind='summary',original_id=summary['original_source_id'],
                                 provenance=dict(operation='REFERENCE_SUMMARY'))
        forged=dict(summary,summary_source_id=source['id'])
        _,manifest=prepare_target(self.runtime,self.store,self.rows+[forged],dict(summary_retention='supersede_selected_generated'))
        self.assertEqual(manifest['supersession_candidates'],[])

    def test_supersession_options_reject_invalid_and_source_only(self):
        for value in ('drop_all',True,[],None):
            with self.assertRaises(ValueError):normalize_targets(dict(summary_retention=value))
        with self.assertRaises(ValueError):normalize_targets(dict(include_history=False,summary_retention='supersede_selected_generated'))

    def test_broad_read_retains_recent_rows_verbatim(self):
        text,manifest=prepare_target(self.runtime,self.store,self.rows,dict(read_scope='filtered_history',keep_recent=2))
        self.assertIn('answer',text);self.assertIn('feedback',text)
        self.assertEqual(manifest['read_ids'],[row['message_id'] for row in self.rows[1:]])
        self.assertEqual(manifest['replaceable_ids'],[self.rows[1]['message_id']])
        summary=row(99,'summary','Handoff')
        result=apply_target(self.rows,manifest,summary)
        self.assertEqual(result,[self.rows[0],summary,*self.rows[2:]])
        self.assertEqual(selection_readback(manifest)['read_only_count'],4)

    def test_exact_replacement_subset_and_empty_mean_none(self):
        options=dict(replace_message_ids=[self.rows[1]['message_id']])
        text,manifest=prepare_target(self.runtime,self.store,self.rows,options)
        self.assertIn('answer',text)
        self.assertEqual(manifest['replaceable_ids'],options['replace_message_ids'])
        self.assertEqual(manifest['summary_after_message_id'],self.rows[1]['message_id'])
        _,empty=prepare_target(self.runtime,self.store,self.rows,dict(replace_message_ids=[]))
        self.assertEqual(empty['replaceable_ids'],[])
        with self.assertRaises(ValueError):apply_target(self.rows,empty,row(99,'summary'))

    def test_invalid_replacement_never_silently_widens_or_partially_applies(self):
        for options in (dict(replace_message_ids=['missing']),dict(replace_message_ids='all'),
                        dict(replace_message_ids=[self.rows[1]['message_id']]*2),
                        dict(keep_recent=1,read_scope='filtered_history',replace_message_ids=[self.rows[-1]['message_id']]),
                        dict(include_history=False,replace_message_ids=[]),dict(read_scope='everything'),
                        dict(roles=['assistant'],replace_message_ids=[self.rows[1]['message_id']])):
            with self.subTest(options=options),self.assertRaises(ValueError):prepare_target(self.runtime,self.store,self.rows,options)
        self.assertFalse(self.store.root.exists())

    def test_read_only_generated_summary_cannot_be_superseded(self):
        generated=self.generated_summary();rows=self.rows+[generated]
        for options in (dict(read_scope='filtered_history',keep_recent=1),dict(replace_message_ids=[self.rows[1]['message_id']])):
            _,manifest=prepare_target(self.runtime,self.store,rows,dict(options,summary_retention='supersede_selected_generated'))
            self.assertIn(generated['message_id'],manifest['read_only_ids'])
            self.assertEqual(manifest['supersession_candidates'],[])
            self.assertIn(generated,apply_target(rows,manifest,row(99,'summary')))

    def test_new_scope_obeys_stale_history_and_explicit_protection(self):
        self.runtime.MESSAGE_POLICY_MODE='explicit'
        rows=copy.deepcopy(self.rows);rows[1]['context_policy']={'protect_compaction':True}
        _,manifest=prepare_target(self.runtime,self.store,rows,dict(read_scope='filtered_history'))
        self.assertNotIn(rows[1]['message_id'],manifest['replaceable_ids'])
        changed=copy.deepcopy(rows);changed[-1]['content']['text']='changed after preview'
        with self.assertRaises(ValueError):apply_target(changed,manifest,row(99))
        forged=copy.deepcopy(manifest);forged['replaceable_ids'].append('not-read')
        with self.assertRaises(ValueError):apply_target(rows,forged,row(99))

    def test_replacement_preview_id_lists_are_bounded(self):
        rows=[row(n,'x') for n in range(100)]
        _,manifest=prepare_target(self.runtime,self.store,rows,dict(replace_message_ids=[item['message_id'] for item in rows[:60]]))
        preview=selection_readback(manifest)
        self.assertEqual(preview['option_replace_ids_omitted'],28)
        self.assertEqual(preview['replaceable_ids_omitted'],28)
        self.assertEqual(preview['read_only_count'],40)
        self.assertEqual(preview['read_only_ids_omitted'],8)

    def test_legacy_selection_and_anchor_unchanged(self):
        _,implicit=prepare_target(self.runtime,self.store,self.rows,dict(keep_recent=2))
        _,explicit=prepare_target(self.runtime,self.store,self.rows,dict(keep_recent=2,read_scope='selected',replace_message_ids=None))
        self.assertEqual(implicit,explicit)
        self.assertEqual(implicit['summary_after_message_id'],self.rows[3]['message_id'])


if __name__=='__main__':unittest.main()
