"""Read-only structural coverage audit, independent of the mapper's symbol walker.

Scope: registered runtime/UI/helper sources and static root-local import reachability.
No runtime imports, GUI, providers or source execution. Not a correctness/security proof.
"""
from pathlib import Path
import argparse
import ast
import hashlib
import json


def audit(root):
    root=Path(root).resolve();reference=root/'aurora_reference_maps'
    paths=('runtime/runtime-function-skeleton.jsonl','ui/ui-function-skeleton.jsonl','runtime/control-plane-function-skeleton.jsonl')
    records=[];sizes={}
    for name in paths:
        p=reference/name
        with p.open(encoding='utf-8') as handle:rows=[json.loads(line) for line in handle if line.strip()]
        sizes[name]=dict(bytes=p.stat().st_size,records=len(rows),files=len({r['file'] for r in rows}))
        records.extend(rows)
    manifest=json.loads((reference/'manifest.json').read_text(encoding='utf-8'))
    # Include zero-symbol registered modules; their absence from JSONL is legitimate.
    registered={n for n in manifest['input_sha256'] if n.endswith('.py') and '/' not in n}
    modules={p.stem:p for p in root.glob('*.py')};trees={}
    def tree(name):
        if name not in trees:trees[name]=ast.parse(modules[name].read_text(encoding='utf-8-sig'))
        return trees[name]
    reachable=set();pending=['aurora2','aurora2_control_panel','aurora_cli','aurora_mcp_server']
    while pending:
        name=pending.pop()
        if name in reachable or name not in modules:continue
        reachable.add(name)
        for node in ast.walk(tree(name)):
            if isinstance(node,ast.Import):pending.extend(a.name.split('.')[0] for a in node.names)
            elif isinstance(node,ast.ImportFrom) and node.module and not node.level:pending.append(node.module.split('.')[0])
    by_file={};errors=[];duplicates=[];keys=set()
    for r in records:
        key=(r['file'],r['line'])
        if key in keys:duplicates.append(key)
        keys.add(key);by_file.setdefault(r['file'],[]).append(r)
    omissions=[];files=[]
    for name in sorted(registered):
        p=root/name
        if not p.exists():errors.append(dict(file=name,error='source_missing'));continue
        nodes={n.lineno:n for n in ast.walk(tree(p.stem)) if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef))}
        rows=by_file.get(name,[]);lines={r['line'] for r in rows}
        for r in rows:
            n=nodes.get(r['line'])
            if n is None or n.name!=r['name'] or n.end_lineno!=r['end_line']:
                errors.append(dict(file=name,line=r['line'],error='name_or_range_mismatch'))
        missing=[dict(file=name,name=n.name,line=n.lineno) for line,n in nodes.items() if line not in lines]
        omissions.extend(missing)
        files.append(dict(file=name,ast_definitions=len(nodes),mapped_definitions=len(rows),omitted=len(missing),
            bytes=p.stat().st_size,sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
    return dict(scope='registered root modules plus static root-local import reachability; dynamic/external imports not resolved',
        skeletons=sizes,registered_modules=len(registered),static_reachable_modules=len(reachable),
        reachable_unmapped=sorted(modules[n].name for n in reachable if modules[n].name not in registered),
        ast_definitions=sum(f['ast_definitions'] for f in files),mapped_definitions=len(records),
        omitted_definitions=omissions,range_errors=errors,duplicate_locations=duplicates,files=files,
        limitations=['Structural coverage is not behavioral or security validation.','Import graph is static, includes optional imports, and excludes non-root packages.',
            'Callbacks, dispatch registries, aliases, decorators and runtime-generated methods need source/contract review.'])


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);p.add_argument('--report',type=Path,required=True)
    p.add_argument('--strict',action='store_true',help='Fail on omissions, missing reachable modules, duplicates or stale source locations.')
    args=p.parse_args();data=audit(args.root);args.report.write_text(json.dumps(data,indent=2),encoding='utf-8')
    print(json.dumps({k:data[k] for k in ('registered_modules','static_reachable_modules','reachable_unmapped','ast_definitions','mapped_definitions')}))
    print(json.dumps(dict(omissions=len(data['omitted_definitions']),range_errors=len(data['range_errors']),duplicates=len(data['duplicate_locations']))))
    return int(args.strict and any(data[k] for k in ('omitted_definitions','range_errors','duplicate_locations','reachable_unmapped')))


if __name__=='__main__':
    import sys
    sys.exit(main())
