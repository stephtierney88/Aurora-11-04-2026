"""Complete-row budgets, reversible source mapping and honest preview accounting."""
import copy
import hashlib
import json
import unittest

import aurora_goal_store as tasks
import aurora_horizon_bundle as bundle
from aurora_horizon_context import preview_horizon_context as preview, validate_context_options
from aurora_horizon_identity import HORIZON_FIELDS, HorizonIdentityLedger
from aurora_horizon_extension_commands import parse_extension_arguments
from aurora_command_contracts import describe_command_contract, validate_command_arguments


class HorizonContextTests(unittest.TestCase):
    def setUp(self):
        self.goal = tasks.Goal('Keep original constraint', id=1)
        self.goal.status = 'Complete'
        stores = {field: [native + ' plan'] for native, field in HORIZON_FIELDS.items()}
        ledger = HorizonIdentityLedger(stores)
        self.task = dict(stores, goals_list=tasks.encode_goals([self.goal], include_identity=True),
                         horizon_identity=ledger.export())
        self.near = bundle.new_extension_entry('same text', goal_uid=self.goal.uid)
        self.extra = bundle.new_extension_entry('same text', goal_uid='a'*32)
        self.source = bundle.from_task_document(self.task, extension=bundle.create_extension(
            near=[self.near], extra_long=[self.extra]))

    def assert_counts(self, p):
        for h, count in p['native_counts'].items():
            self.assertEqual(count, sum(p[key][h] for key in
                ('shown_by_native','omitted_by_disabled','omitted_by_cap','omitted_by_budget')))
        self.assertEqual(p['shown_count']+p['omitted_count'],sum(p['native_counts'].values()))
        self.assertLessEqual(len(p['text']),p['options']['max_chars'])

    def test_modes_preserve_source_ids_and_duplicate_text(self):
        before=copy.deepcopy(self.source)
        full=preview(self.source,extension_enabled=True)
        collapsed=preview(self.source,extension_enabled=True,view='collapsed')
        self.assertEqual(preview(self.source,extension_enabled=True),full)
        self.assertEqual(self.source,before)
        self.assertEqual(full['source_version'],collapsed['source_version'])
        self.assertNotEqual(full['text_sha256'],collapsed['text_sha256'])
        self.assertEqual([r['entry_id'] for r in full['entries']],
                         [r['entry_id'] for r in collapsed['entries']])
        self.assertEqual(collapsed['entries'][1]['native_horizon'],'near')
        self.assertEqual(collapsed['entries'][1]['display_horizon'],'short')
        self.assertEqual(full['text'].count('same text'),2)
        self.assert_counts(full);self.assert_counts(collapsed)

    def test_disabled_rows_do_not_steal_collapsed_quota(self):
        p=preview(self.source,view='collapsed',rows_per_bucket=1)
        self.assertEqual(p['shown_by_native']['short'],1)
        self.assertEqual(p['omitted_by_disabled']['near'],1)
        self.assertEqual(p['omitted_by_cap']['short'],0)
        self.assertNotIn('same text',p['text'])
        self.assert_counts(p)

    def test_collapsed_cap_reports_native_omissions_without_evicting(self):
        p=preview(self.source,extension_enabled=True,view='collapsed',rows_per_bucket=1)
        self.assertEqual(p['shown_by_native']['near'],1)
        self.assertEqual(p['omitted_by_cap']['short'],1)
        self.assertEqual(p['omitted_by_cap']['extra_long'],1)
        self.assert_counts(p)

    def test_zero_cap_is_explicit_empty_not_empty_storage(self):
        p=preview(self.source,extension_enabled=True,rows_per_bucket=0)
        self.assertEqual(p['shown_count'],0)
        self.assertEqual(p['omitted_count'],6)
        self.assertEqual(p['omitted_by_cap'],p['native_counts'])
        self.assertIn('Shown: 000000; omitted: 000006',p['text'])
        self.assert_counts(p)

    def test_budget_omits_whole_long_row_but_later_short_rows_can_fit(self):
        self.source['extension']['rows']['near'][0]['text']='LONG'*5000
        p=preview(self.source,extension_enabled=True,max_chars=2500)
        self.assertEqual(p['omitted_by_budget']['near'],1)
        self.assertEqual(p['shown_by_native']['short'],1)
        self.assertNotIn('LONG',p['text'])
        self.assertEqual(len(self.source['extension']['rows']['near'][0]['text']),20000)
        self.assert_counts(p)

    def test_tiny_budget_includes_envelope_and_explicit_omission(self):
        p=preview(self.source,extension_enabled=True,max_chars=512)
        self.assertEqual(p['shown_count'],0)
        self.assertEqual(sum(p['omitted_by_budget'].values()),6)
        self.assert_counts(p)

    def test_link_status_and_goal_state_are_exact_not_text_guesses(self):
        p=preview(self.source,extension_enabled=True)
        rows=[json.loads(line) for line in p['text'].splitlines() if line.startswith('{')]
        near=next(r for r in rows if r['native_horizon']=='near')
        extra=next(r for r in rows if r['native_horizon']=='extra_long')
        self.assertEqual((near['goal_status'],near['link_state']),('Complete','resolved'))
        self.assertEqual((extra['goal_status'],extra['link_state']),(None,'missing'))
        self.assertEqual(rows[0]['goal_status'],None)

    def test_unicode_multiline_commands_and_legacy_structured_rows_are_literal(self):
        literal='café; CLEAR_CHAT();\n"quoted" \\u0000'
        self.source['extension']['rows']['near'][0]['text']=literal
        p=preview(self.source,extension_enabled=True)
        near=next(json.loads(line) for line in p['text'].splitlines()
                  if line.startswith('{') and '"native_horizon":"near"' in line)
        self.assertEqual(near['text'],literal)
        legacy=bundle.from_task_document({'goals_list':[], 'pinned_immediate_actions':[{'plan':'keep nested'}]})
        row=next(json.loads(line) for line in preview(legacy)['text'].splitlines() if line.startswith('{'))
        self.assertEqual(row['text'],{'plan':'keep nested'})
        self.assertIsNone(row['entry_id'])

    def test_unknown_coverage_is_not_deliberately_empty(self):
        p=preview(bundle.from_task_document({'goals_list':[]}),extension_enabled=True)
        self.assertEqual(p['coverage']['immediate'],'not_recorded')
        self.assertEqual(p['coverage']['near'],'not_recorded')
        self.assert_counts(p)

    def test_candidate_accounting_matches_literal_text_and_disclaims_full_request(self):
        from aurora_context_accounting import inspect_payload
        p=preview(self.source,extension_enabled=True)
        expected=inspect_payload({'messages':[{'role':'system','content':p['text']}]})
        self.assertEqual(p['candidate_accounting'],expected)
        self.assertEqual(p['text_sha256'],hashlib.sha256(p['text'].encode()).hexdigest())
        self.assertTrue(p['preview_only'])
        self.assertFalse(p['prompt_inclusion']);self.assertFalse(p['mutation'])
        self.assertIn('not the current/next whole request',p['scope'])

    def test_largest_selection_never_loses_rows_to_internal_pagination(self):
        task={field:[str(i) for i in range(40)] for field in HORIZON_FIELDS.values()}
        task['goals_list']=[]
        ext=bundle.create_extension(near=[bundle.new_extension_entry(str(i)) for i in range(40)],
            extra_long=[bundle.new_extension_entry(str(i)) for i in range(40)])
        p=preview(bundle.from_task_document(task,extension=ext),extension_enabled=True,
                  rows_per_bucket=32,max_chars=64000)
        self.assertEqual(p['shown_count'],192)
        self.assertEqual(sum(p['omitted_by_cap'].values()),48)
        self.assert_counts(p)

    def test_cancel_during_rows_or_accounting_leaves_source_untouched(self):
        before=copy.deepcopy(self.source)
        for cut in (1,3,8,9):
            calls=[]
            def cancel():
                calls.append(1)
                if len(calls)==cut: raise RuntimeError('cancelled')
            with self.assertRaisesRegex(RuntimeError,'cancelled'):
                preview(self.source,extension_enabled=True,check_cancel=cancel)
            self.assertEqual(self.source,before)

    def test_invalid_options_reject_without_coercion_or_extra_arguments(self):
        for kwargs in (dict(view='all'),dict(rows_per_bucket=True),dict(rows_per_bucket=-1),
                       dict(rows_per_bucket=33),dict(max_chars=511),dict(max_chars=64001),dict(max_chars=8000.0)):
            with self.assertRaises(ValueError):validate_context_options(**kwargs)
        for args in (['all'],['full','-1'],['full','1.5'],['full','33'],['full','5','511'],['full','5','8000','x']):
            with self.assertRaises(ValueError):validate_command_arguments('PREVIEW_HORIZON_CONTEXT',args)
        self.assertEqual(parse_extension_arguments('PREVIEW_HORIZON_CONTEXT',[]),
                         dict(view='full',rows_per_bucket=5,max_chars=8000))
        contract=describe_command_contract('PREVIEW_HORIZON_CONTEXT')
        self.assertEqual([p['name'] for p in contract['parameters']],['view','rows_per_bucket','max_chars'])


if __name__=='__main__':unittest.main()
