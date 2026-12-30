import ast
import base64
from copy import deepcopy
import json
from pathlib import Path
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import aurora_message_card_search as search
from aurora_message_card_reads import inspect_or_read
from aurora_runtime_work import WorkCancelled
from aurora_command_contracts import validate_command_arguments, describe_command_contract, command_failure_stops_batch

ROOT = Path(__file__).resolve().parents[1]


def message(identity='one', text='Original amber target'):
    return dict(message_id=identity,role='assistant',content=dict(type='text',text=text),
        description='Short amber result',summary='Detailed blue explanation',preferred_view='summary',
        files=[dict(label='Fixture file',roles=['read'],evidence='claimed',
                    reference=dict(uri='fixture.py',revision=None,availability='recorded'))],sections=[])


def args(options):
    return [search.encode_search_command(options).split('(',1)[1][:-1]]


class MessageCardSearchTests(unittest.TestCase):
    def test_missing_display_fallback_does_not_change_search_match_fields(self):
        self.rows[0].pop('description');before=deepcopy(self.rows)
        for fallback,effective in [('next_available','summary'),('original','original'),('empty','unavailable')]:
            with self.subTest(fallback=fallback):
                hit=self.page(message_ids=['one'],view='description',missing_view=fallback)['hits'][0]
                self.assertEqual(hit['requested_view'],'description');self.assertEqual(hit['view'],effective)
                self.assertIn('missing',str(hit['notices']))
        page=self.page(query='amber',fields=['description'],message_ids=['one'],view='summary')
        self.assertEqual(page['hits'],[]);self.assertEqual(page['coverage']['unavailable_selected_fields'],1)
        self.assertEqual(self.rows,before)

    def test_unknown_missing_view_rejects(self):
        with self.assertRaises(ValueError):self.page(missing_view='guess')

    def setUp(self):
        self.rows=[message(),message('two','Second blue item'),message('three','Last amber item')]
        self.outputs=[]; self.published=[]
        self.runtime=SimpleNamespace(HISTORY_LOCK=threading.RLock(),get_chat_history_store=lambda:self.rows,
            COMMAND_WORK=SimpleNamespace(current=lambda:SimpleNamespace(check=lambda:None)),WorkCancelled=WorkCancelled,
            COMMAND_READBACKS=SimpleNamespace(record_chars=6000),READBACK_SCOPE='reviewed',TASK_CONTINUATION_MODE='bounded',
            sanitize_sensitive_payload=deepcopy,display_message=lambda *a:self.outputs.append(a),
            publish_command_discovery=lambda *a:self.published.append(a))

    def page(self, **options):
        return search.search(self.rows,options)

    def next_options(self,first,**base):
        return dict(base,offset=first['coverage']['next_offset'],expected_version=first['version'],
                    source_rows=first['coverage']['source_rows'])

    def test_default_match_uses_original_but_saved_display_can_differ(self):
        page=self.page(query='amber')
        self.assertEqual([h['message_id'] for h in page['hits']],['one','three'])
        self.assertEqual(page['hits'][0]['view'],'summary')
        self.assertEqual(page['hits'][0]['text'],'Detailed blue explanation')
        self.assertIn('amber',page['hits'][0]['match_excerpt']['text'])
        self.assertEqual(page['hits'][0]['matched_fields'],['original'])

    def test_matched_comparisons_keep_every_view_independent_of_matching(self):
        for fields in [['original'],['description'],['summary'],list(search.FIELDS)]:
            for query in ['', 'AMBER', 'blue','missing','target']:
                expected=[r['message_id'] for r in self.rows if not query or any(
                    query.casefold() in (r['content']['text'] if f=='original' else r[f]).casefold() for f in fields)]
                for view in search.VIEWS:
                    with self.subTest(fields=fields,query=query,view=view):
                        got=self.page(query=query,fields=fields,view=view,limit=10)
                        self.assertEqual([h['message_id'] for h in got['hits']],expected)

    def test_views_do_not_change_stored_preferences_or_history(self):
        before=deepcopy(self.rows)
        for view in search.VIEWS:self.page(view=view)
        self.assertEqual(self.rows,before)

    def test_expansion_has_exact_read_message_revision(self):
        hit=self.page(query='amber')['hits'][0]
        read=inspect_or_read(self.rows,[hit['message_id'],hit['revision'],'original','0','100'])
        self.assertEqual(read['value'],self.rows[0]['content']['text'])

    def test_description_links_summary_original_files_but_summary_not_description(self):
        description=self.page(view='description',max_links=8)['hits'][0]
        self.assertEqual([r.get('field') for r in description['references'][:2]],['Summary','Original'])
        summary=self.page(view='summary',max_links=8)['hits'][0]
        self.assertNotIn('Description',[r.get('field') for r in summary['references']])
        self.assertEqual(summary['references'][-1]['reference']['availability'],'recorded')

    def test_missing_empty_and_unsupported_fields_stay_distinct(self):
        del self.rows[0]['summary'];self.rows[1]['summary']='';self.rows[2]['summary']=[]
        hits=self.page(view='summary',limit=10)['hits']
        self.assertEqual([h['view'] for h in hits],['original','summary','original'])
        self.assertIn('missing',hits[0]['notices'][0]);self.assertEqual(hits[1]['text'],'')
        self.assertIn('unsupported',hits[2]['notices'][0])

    def test_unavailable_match_fields_reported_and_never_fabricated(self):
        del self.rows[0]['summary'];self.rows[1]['summary']=None
        page=self.page(query='blue',fields=['summary'])
        self.assertEqual(page['coverage']['unavailable_selected_fields'],2)
        self.assertEqual([h['message_id'] for h in page['hits']],['three'])

    def test_nontext_data_not_searched_or_returned(self):
        self.rows=[dict(message(),content=dict(type='image',data='IMAGE_PRIVATE_DATA'))]
        self.assertEqual(self.page(query='IMAGE_PRIVATE_DATA')['hits'],[])
        page=self.page(view='original')
        self.assertNotIn('IMAGE_PRIVATE_DATA',json.dumps(page))
        self.assertEqual(page['hits'][0]['original_status'],'non_text_or_unavailable')

    def test_literal_metacharacters_not_guessed_as_expressions(self):
        self.rows=[message('a','a*b? AND (yes) "exact"'),message('b','ab AND yes exact')]
        for query in ['*','?','(yes)','"exact"']:
            self.assertEqual([h['message_id'] for h in self.page(query=query)['hits']],['a'])

    def test_unicode_casefold_excerpt_uses_original_coordinates(self):
        text='x'*130+' Straße KELVIN 地図😀 '+'z'*150
        self.rows=[message('unicode',text)]
        for query in ['STRASSE','kelvin','地図😀','SSE']:
            excerpt=self.page(query=query)['hits'][0]['match_excerpt']
            start=excerpt['offset'];end=start+len(excerpt['text'])
            self.assertEqual(excerpt['text'],text[start:end])
            self.assertIn(query.casefold(),excerpt['text'].casefold())
            self.assertEqual(len(text),excerpt['omitted_before']+len(excerpt['text'])+excerpt['omitted_after'])

    def test_empty_query_roles_and_exact_ids_are_composable(self):
        self.rows[1]['role']='user'
        page=self.page(roles=['user'],message_ids=['two','not-found'])
        self.assertEqual([h['message_id'] for h in page['hits']],['two'])
        self.assertTrue(page['match']['filter_only']);self.assertEqual(page['coverage']['missing_selected_ids'],['not-found'])

    def test_missing_invalid_ids_disclosed_and_duplicates_fail_closed(self):
        self.rows += [dict(content='legacy'),None,dict(message_id='../not-an-id')]
        self.assertEqual(self.page()['coverage']['omitted_without_exact_id'],3)
        self.rows.append(deepcopy(self.rows[0]))
        with self.assertRaisesRegex(ValueError,'duplicate'):self.page()

    def test_pages_cover_exact_results_once(self):
        first=self.page(limit=1);second=self.page(**self.next_options(first,limit=1));third=self.page(**self.next_options(second,limit=1))
        self.assertEqual([p['hits'][0]['message_id'] for p in [first,second,third]],['one','two','three'])
        self.assertIsNone(third['coverage']['next_offset'])
        self.assertEqual(third['coverage']['omitted_before'],2)

    def test_appended_readbacks_do_not_break_frozen_prefix_pages(self):
        first=self.page(limit=1)
        self.rows.append(message('four','New appended message'))
        second=self.page(**self.next_options(first,limit=1))
        self.assertEqual(first['version'],second['version'])
        self.assertEqual(second['coverage']['later_rows_not_searched'],1)
        self.assertEqual(second['coverage']['total_matches'],3)

    def test_mutations_anywhere_in_prefix_invalidate_page(self):
        for operation in ('text','metadata','delete','reorder'):
            with self.subTest(operation=operation):
                self.setUp();first=self.page(limit=1);options=self.next_options(first,limit=1)
                if operation=='text':self.rows[-1]['content']['text']='changed'
                if operation=='metadata':self.rows[-1]['important']=True
                if operation=='delete':self.rows.pop()
                if operation=='reorder':self.rows.reverse()
                with self.assertRaises(ValueError):self.page(**options)

    def test_query_and_display_changes_invalidate_page(self):
        first=self.page(limit=1)
        for change in [dict(query='amber'),dict(view='original'),dict(limit=2),dict(fields=['summary'])]:
            options=self.next_options(first,limit=1);options.update(change)
            with self.assertRaisesRegex(ValueError,'changed'):self.page(**options)

    def test_empty_end_and_invalid_offsets(self):
        self.assertEqual(self.page(query='absent')['coverage']['total_matches'],0)
        first=self.page(limit=10)
        options=dict(limit=10,offset=3,expected_version=first['version'],source_rows=3)
        self.assertEqual(self.page(**options)['hits'],[])
        with self.assertRaisesRegex(ValueError,'Offset'):self.page(**dict(options,offset=4))

    def test_preview_and_reference_omissions_explicit(self):
        hit=self.page(view='description',text_chars=5,max_links=1)['hits'][0]
        self.assertEqual(hit['text'],'Short');self.assertIn('shortened',hit['notices'][-1])
        self.assertEqual(hit['omitted_references'],2)

    def test_source_limits_reject_instead_of_partial_success(self):
        with patch.object(search,'MAX_ROWS',2):
            with self.assertRaises(ValueError):self.page()
        with patch.object(search,'MAX_SOURCE_BYTES',2):
            with self.assertRaisesRegex(ValueError,'partial'):self.page()
        with patch.object(search,'MAX_MESSAGE_BYTES',2):
            with self.assertRaises(ValueError):self.page()
        with self.assertRaises(ValueError):search.search(None,{})

    def test_command_encoding_and_shared_pre_dispatch_contract(self):
        options=dict(query='"hi, map" 地図',fields=['original','summary'])
        parsed=search.parse_arguments(args(options));self.assertEqual(parsed['query'],options['query'])
        validate_command_arguments(search.COMMAND,args(options))
        self.assertEqual(describe_command_contract(search.COMMAND)['max_arguments'],1)
        self.assertTrue(command_failure_stops_batch(search.COMMAND))

    def test_strict_options_and_no_full_turn_claim(self):
        invalid=[{'query':None},{'fields':[]},{'fields':['original','original']},{'fields':['tags']},
                 {'view':'Full_verbatim_all'},{'semantic':True},{'limit':True},{'offset':1},
                 {'roles':['boss']},{'message_ids':['../path']},{'max_links':9}, {'text_chars':0},
                 {'expected_version':'latest'},{'expected_version':'a'*64},{'source_rows':2},
                 {'query':'x'*257},{'roles':[{}]},{'limit':float('nan')}]
        for option in invalid:
            with self.subTest(option=option),self.assertRaises(ValueError):search.normalize_options(option)
        for encoded in ['!','e30=extra',base64.urlsafe_b64encode(b'{"query":"a","query":"b"}').decode()]:
            with self.assertRaises(ValueError):search.parse_arguments([encoded])

    def test_runtime_output_is_bounded_redacted_and_observed(self):
        self.rows=[message(text='SECRET amber')]
        self.runtime.sanitize_sensitive_payload=lambda x:json.loads(json.dumps(x).replace('SECRET','[redacted]'))
        result=search.execute(self.runtime,args({'query':'amber','view':'original'}),True)
        self.assertTrue(result['success']);self.assertEqual(result['effect_status'],'observed')
        self.assertNotIn('SECRET',json.dumps(result));self.assertTrue(result['readback']['content_redacted'])
        self.assertLessEqual(len(json.dumps(result,ensure_ascii=True)),search.MAX_RESULT_CHARS)

    def test_capacity_failure_returns_no_partial_hit(self):
        self.runtime.COMMAND_READBACKS.record_chars=1100
        result=search.execute(self.runtime,args({}),True)
        self.assertFalse(result['success']);self.assertNotIn('readback',result);self.assertIn('capacity',result['reason'])

    def test_cancellation_before_during_and_after_search_emits_no_success(self):
        for call in (1,2,5,8,9):
            with self.subTest(call=call):
                self.setUp();calls=[]
                def check():
                    calls.append(1)
                    if len(calls)==call:raise WorkCancelled('fixture')
                self.runtime.COMMAND_WORK.current=lambda:SimpleNamespace(check=check)
                with self.assertRaises(WorkCancelled):search.execute(self.runtime,args({}),True)
                self.assertFalse(self.outputs);self.assertFalse(self.published)

    def test_legacy_and_reviewed_delivery_paths_unchanged(self):
        search.execute(self.runtime,args({}),False);self.assertFalse(self.published)
        self.runtime.READBACK_SCOPE='legacy';search.execute(self.runtime,args({}),False)
        self.assertEqual(len(self.published),1)
        search.execute(self.runtime,args({}),True);self.assertEqual(len(self.published),1)

    def test_no_file_network_process_or_model_access(self):
        before=deepcopy(self.rows)
        with patch('builtins.open',side_effect=AssertionError('file')),patch.object(Path,'open',side_effect=AssertionError('path')), \
             patch('socket.socket',side_effect=AssertionError('network')),patch('subprocess.Popen',side_effect=AssertionError('process')):
            self.assertTrue(search.execute(self.runtime,args({}),True)['success'])
        self.assertEqual(self.rows,before)

    def test_real_runtime_dispatch_readonly_and_batch_registration(self):
        source=(ROOT/'aurora2.py').read_text(encoding='utf-8-sig');tree=ast.parse(source)
        node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='search_message_cards_command')
        scope={'sys':SimpleNamespace(modules={'fixture':self.runtime}),'__name__':'fixture'}
        exec(compile(ast.Module(body=[node],type_ignores=[]),'runtime-wrapper','exec'),scope)
        self.assertTrue(scope['search_message_cards_command'](args({}),True)['success'])
        dispatch=next(n.value for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='command_dispatch' for t in n.targets))
        bindings={k.value:v.id for k,v in zip(dispatch.keys,dispatch.values) if isinstance(k,ast.Constant) and isinstance(v,ast.Name)}
        self.assertEqual(bindings[search.COMMAND],'search_message_cards_command')
        updates=[n for n in ast.walk(tree) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and isinstance(n.func.value,ast.Name) and n.func.value.id=='READONLY_OPERATOR_COMMANDS']
        self.assertTrue(any(search.COMMAND in ast.literal_eval(n.args[0]) for n in updates))
        prepare=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='prepare_command_batch')
        self.assertIn(search.COMMAND,ast.unparse(prepare))

    def test_real_ingress_result_receipt_and_standalone_batch_rule(self):
        from tests.test_aurora_command_ingress import RuntimeIngressTests
        fixture=RuntimeIngressTests();fixture.setUp()
        try:
            fixture.scope['command_dispatch'][search.COMMAND]=lambda a,u:search.execute(self.runtime,a,u)
            command=search.encode_search_command(dict(query='amber'))
            self.assertFalse(fixture.scope['is_external_mutation_command'](command))
            before=deepcopy(self.rows)
            rejected=fixture.scope['handle_commands'](command+'; SHOW_RUNTIME()')
            self.assertFalse(rejected['success']);self.assertFalse(self.outputs)
            result=fixture.scope['handle_commands'](command)
            self.assertTrue(result['success'],result)
            self.assertEqual(len(result['history_command_results']),1)
            receipt=result['history_command_results'][0]
            self.assertEqual(receipt['command'],search.COMMAND)
            self.assertEqual(receipt['readback']['coverage']['total_matches'],2)
            self.assertEqual(self.rows,before)
        finally:fixture.doCleanups()


if __name__=='__main__':unittest.main()
