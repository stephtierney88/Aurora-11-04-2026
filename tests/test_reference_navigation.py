"""Mapping fidelity, bounded pages and guarded retirement; no application imports."""
from pathlib import Path
import ast
import hashlib
import json
import tempfile
import unittest
from unittest.mock import patch

from tools.aurora_maps import generate_maps as m,navigation as nav
from tools.generate_aurora_references import obsolete_navigation


class ReferenceNavigationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='aurora-reference-audit-');self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve();self.source=self.root/'aurora_chat_example.py'

    def symbols(self,source):
        self.source.write_text(source,encoding='utf-8');return m.collect_symbols(self.source,m.classify_runtime)

    def test_shared_parse_keeps_handler_match_and_nested_statement_definitions(self):
        source = """def route(x):
    try:
        match x:
            case 1:
                def chosen():
                    return branch()
                return chosen()
    except ValueError:
        class Fallback:
            def run(self):
                return recover()
    finally:
        if x:
            async def finish():
                return await done()
command_dispatch = {'ROUTE':route}
pyautogui_dispatch = {}
"""
        standalone = self.symbols(source)
        tree = ast.parse(source)
        with patch.object(ast, "parse", side_effect=AssertionError("reparsed the runtime")):
            shared = m.collect_symbols(self.source, m.classify_runtime, tree=tree)
            commands = m.parse_command_dispatch(self.source, tree=tree)
        self.assertEqual(shared, standalone)
        self.assertEqual(commands, {"ROUTE": "route"})
        self.assertEqual([s.simple_name for s in shared], ["route", "chosen", "Fallback", "run", "finish"])
        self.assertNotIn("recover", shared[0].calls)

    def records(self,source):
        symbols=self.symbols(source)
        with patch.object(m,'ROOT',self.root):return [json.loads(x) for x in m.build_function_skeleton_records(self.source,symbols)]

    def test_nested_and_conditional_definitions_are_present_with_lexical_names(self):
        rows=self.records('''if True:
    def guarded():
        class Local:
            def method(self):
                def callback(): return 1
                return callback()
        return Local()
''')
        self.assertEqual([r['qualname'] for r in rows],['guarded','guarded.<locals>.Local','guarded.<locals>.Local.method','guarded.<locals>.Local.method.<locals>.callback'])
        self.assertEqual(len({r['line'] for r in rows}),4)

    def test_nested_returns_calls_and_yields_do_not_leak_to_parent(self):
        rows=self.records('''def outer():
    def inner():
        external()
        yield 1
    return 4
''')
        self.assertEqual(rows[0]['returns']['style'],'value');self.assertFalse(rows[0]['returns']['yields'])
        self.assertEqual(rows[0]['unresolved_calls'],[]);self.assertEqual(rows[1]['returns']['style'],'yields')

    def test_receiver_identity_does_not_make_false_recursive_ui_edges(self):
        rows=self.records('''class Dialog:
    def __init__(self): super().__init__()
    def poll(self):
        self.job.poll()
        self.refresh()
    def refresh(self): return None
''')
        self.assertEqual(rows[1]['internal_calls'],[]);self.assertEqual(rows[2]['internal_calls'],['Dialog.refresh'])
        self.assertIn('self.job.poll',rows[2]['unresolved_calls'])

    def test_parameter_or_assignment_shadow_does_not_link_global_function(self):
        rows=self.records('''def target(): return 1
def caller(target): return target()
def assigned():
    target = supplier()
    return target()
def closure():
    def target(): return 2
    return target()
''')
        by={r['qualname']:r for r in rows}
        self.assertFalse(by['caller']['internal_calls']);self.assertFalse(by['assigned']['internal_calls'])
        self.assertEqual(by['closure']['internal_calls'],['closure.<locals>.target'])

    def test_conditional_duplicate_name_is_not_resolved_as_one_target(self):
        rows=self.records('''if flag:
    def same(): return 1
else:
    def same(): return 2
def caller(): return same()
''')
        self.assertEqual(len(rows),3);self.assertEqual(rows[-1]['internal_calls'],[]);self.assertIn('same',rows[-1]['unresolved_calls'])

    def test_signatures_retain_positional_and_keyword_only_markers(self):
        symbols=self.symbols('def f(a, /, b=3, *, c=None, **kw): return a\n')
        self.assertEqual(m.format_args_for_index(symbols[0].args),'(a, /, b=3, *, c=None, **kw)')
        rows=self.records("def f(x='"+'a'*140+"'): return x\n")
        self.assertTrue(rows[0]['signature_fragments_truncated'])
        self.assertFalse(self.records('def f(x=...): return x\n')[0]['signature_fragments_truncated'])

    def test_internal_calls_are_not_silently_cut_at_forty(self):
        source='\n'.join(f'def f{i}(): return {i}' for i in range(45))+'\ndef caller():\n'+''.join(f'    f{i}()\n' for i in range(45))
        row=self.records(source)[-1];self.assertEqual(row['internal_call_count'],45);self.assertEqual(len(row['internal_calls']),45)

    def stage(self,source=None):
        rows=self.records(source or '\n'.join(f'def f{i}(x={i}): return x' for i in range(100)))
        stage=self.root/'refs';(stage/'runtime').mkdir(parents=True);(stage/'ui').mkdir()
        for name in ('runtime/runtime-function-skeleton.jsonl','ui/ui-function-skeleton.jsonl'):(stage/name).write_text('')
        (stage/'runtime/control-plane-function-skeleton.jsonl').write_text('\n'.join(json.dumps(r) for r in rows)+'\n')
        outputs=nav.generate(self.root,stage,(self.source,));return stage,rows,outputs

    def test_module_pages_are_bounded_and_lossless_and_lookup_paginates(self):
        stage,rows,outputs=self.stage();index=json.loads((stage/'runtime/skeleton-index.json').read_text())
        restored=[]
        for page in index['modules'][self.source.name]['pages']:
            self.assertLessEqual((stage/page).stat().st_size,nav.PAGE_BYTES)
            restored.extend(json.loads(line) for line in (stage/page).read_text().splitlines())
        self.assertEqual(restored,rows);self.assertGreater(len(index['pages']),1)
        first=nav.lookup(stage,self.source.name,limit=3);self.assertEqual(first['next_offset'],3)
        second=nav.lookup(stage,self.source.name,offset=3,limit=3);self.assertEqual(second['records'][0],rows[3])
        self.assertEqual(nav.lookup(stage,self.source.name,'f99')['total_matches'],1)
        before={n:(stage/n).read_bytes() for n in outputs};nav.generate(self.root,stage,(self.source,))
        self.assertEqual(before,{n:(stage/n).read_bytes() for n in outputs})

    def test_corrupt_or_escaping_page_refuses_without_partial_output(self):
        stage,_,_=self.stage();index=json.loads((stage/'runtime/skeleton-index.json').read_text());page=index['modules'][self.source.name]['pages'][0]
        (stage/page).write_bytes(b'changed')
        with self.assertRaises(ValueError):nav.lookup(stage,self.source.name)
        index['modules'][self.source.name]['pages']=['../../outside.jsonl'];(stage/'runtime/skeleton-index.json').write_text(json.dumps(index))
        with self.assertRaises(ValueError):nav.lookup(stage,self.source.name)

    def test_empty_module_visible_and_oversized_record_refuses(self):
        stage,_,_=self.stage('VALUE=1\n');index=json.loads((stage/'runtime/skeleton-index.json').read_text())
        self.assertEqual(index['modules'][self.source.name]['symbols'],0)
        self.assertEqual(nav.lookup(stage,self.source.name)['records'],[])
        row=dict(file=self.source.name,line=1,qualname='f',doc='x'*nav.PAGE_BYTES)
        (stage/'runtime/control-plane-function-skeleton.jsonl').write_text(json.dumps(row)+'\n')
        with self.assertRaises(ValueError):nav.generate(self.root,stage,(self.source,))

    def test_duplicate_module_records_refuse_generation(self):
        stage,rows,_=self.stage('def f(): pass\n')
        with (stage/'runtime/control-plane-function-skeleton.jsonl').open('a') as f:f.write(json.dumps(rows[0])+'\n')
        with self.assertRaises(ValueError):nav.generate(self.root,stage,(self.source,))

    def test_only_unchanged_manifest_owned_navigation_can_be_retired(self):
        stage,_,_=self.stage();owned=stage/'runtime/symbols-old-001.jsonl';owned.write_bytes(b'owned\n')
        unowned=stage/'runtime/symbols-personal-001.jsonl';unowned.write_text('user work')
        (stage/'manifest.json').write_text(json.dumps(dict(output_sha256={'runtime/'+owned.name:hashlib.sha256(owned.read_bytes()).hexdigest()})))
        self.assertEqual(obsolete_navigation(stage,set()),[owned]);self.assertTrue(unowned.exists())
        owned.write_text('modified')
        with self.assertRaises(ValueError):obsolete_navigation(stage,set())
        self.assertTrue(owned.exists());self.assertTrue(unowned.exists())


if __name__=='__main__':unittest.main()
