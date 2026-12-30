"""Deterministic bounded navigation over the complete existing skeletons.

The full JSONL files remain compatibility/search views. Pages are derived records,
not a second source authority. Prefix groups are navigation labels, not call proof.
"""
from collections import defaultdict
import hashlib
import json
from pathlib import Path

PAGE_BYTES=32768
GROUPS={
    'runtime':'Runtime, transport and device boundaries',
    'chats':'Chats, console and workspace requests',
    'agents':'Agent/provider ownership and reviewed jobs',
    'direct':'Direct file and process workers',
    'context':'Context selection, summaries and message policy',
    'history':'Transcripts, archives and conversation cards',
    'retrieval':'Memory, Horizons, search and references',
    'control':'Commands, settings, recovery and receipts',
    'ui':'Control Panel layout and shared widgets',
    'adapters':'External read-only adapters',
    'other':'Other registered helpers (inspect before inferring ownership)',
}


def family(name):
    stem=Path(name).stem
    if stem.startswith('aurora_chatgpt'):return 'runtime'
    if stem.startswith(('aurora_environment','aurora_browser_fixture','aurora_job_history','aurora_offline_jobs')):return 'agents'
    if stem.startswith('aurora_recording'):return 'history'
    if stem=='aurora_compaction_targets':return 'context'
    if stem=='aurora_default_profiles':return 'control'
    if stem=='aurora_gameplay_scene':return 'runtime'
    if stem in ('aurora2_control_panel','aurora_workspace','aurora_panel_layout','aurora_little_buddy') or stem.startswith(('aurora_avatar','aurora_support','aurora_buddy')):return 'ui'
    if stem.startswith('aurora_chat'):return 'chats'
    if stem.startswith(('aurora_agent','aurora_model_setup','aurora_model_job','aurora_worker','aurora_provider_admission')):return 'agents'
    if stem.startswith('aurora_direct'):return 'direct'
    if stem.startswith(('aurora_transcript','aurora_archive','aurora_historical','aurora_card','aurora_message_card','aurora_conversation')):return 'history'
    if stem.startswith(('aurora_context','aurora_summary','aurora_init','aurora_history_presets','aurora_message_policy','aurora_message_annotations','aurora_message_views','aurora_image_history')):return 'context'
    if stem.startswith(('aurora_horizon','aurora_episodic','aurora_goal','aurora_navigation','aurora_workspace_navigation','aurora_reference','aurora_selective','aurora_selected','aurora_search','aurora_retrieval','aurora_attachment','aurora_memory')):return 'retrieval'
    if stem.startswith(('aurora_command','aurora_settings','aurora_control','aurora_recovery','aurora_input_recovery','aurora_readback','aurora_delivery','aurora_pending','aurora_cli','aurora_validation','aurora_preflight','aurora_message_route','aurora_provider_recovery','aurora_retention','aurora_history_controls')):return 'control'
    if stem.startswith(('blender_','fl_studio_','obs_','aurora_mcp','aurora_portal','aurora_external','aurora_notification')):return 'adapters'
    if stem.startswith(('aurora_capture','aurora_input_ownership','aurora_runtime','aurora_task','aurora_dynamic','aurora_observation','aurora_responses','aurora_codex','aurora_subscription','aurora_auth','aurora_model','aurora_provider','aurora_execution')) or stem=='aurora2':return 'runtime'
    if stem.endswith(('_panel','_dialog','_widgets')) or stem in ('aurora_switchboard',):return 'ui'
    return 'other'


def generate(root,stage,source_paths):
    root=Path(root);stage=Path(stage);by_file=defaultdict(list)
    for name in ('runtime/runtime-function-skeleton.jsonl','runtime/control-plane-function-skeleton.jsonl','ui/ui-function-skeleton.jsonl'):
        with (stage/name).open(encoding='utf-8') as handle:
            for line in handle:
                if line.strip():
                    row=json.loads(line);by_file[row['file']].append(row)
    paths={p.relative_to(root).as_posix():p for p in source_paths};outputs=set();modules={};pages={}
    if set(by_file)-set(paths):raise ValueError('Skeleton has an unregistered module.')
    def write(name,data):
        path=stage/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data);outputs.add(name)
    for file in sorted(paths):
        rows=sorted(by_file[file],key=lambda r:(r['line'],r['qualname']));seen=set()
        for row in rows:
            key=(row['line'],row['qualname'])
            if key in seen:raise ValueError('Duplicate skeleton location: '+file)
            seen.add(key)
        module_pages=[];chunk=[];size=0;number=1
        def flush():
            nonlocal chunk,size,number
            if not chunk:return
            name=f'runtime/symbols-{Path(file).stem}-{number:03}.jsonl';data=b''.join(chunk)
            write(name,data);pages[name]=dict(bytes=len(data),records=len(chunk),sha256=hashlib.sha256(data).hexdigest())
            module_pages.append(name);number+=1;chunk=[];size=0
        for row in rows:
            wire=(json.dumps(row,sort_keys=True,ensure_ascii=True)+'\n').encode()
            if len(wire)>PAGE_BYTES:raise ValueError('Skeleton record exceeds page bound: '+file+':'+row['qualname'])
            if size+len(wire)>PAGE_BYTES:flush()
            chunk.append(wire);size+=len(wire)
        flush()
        modules[file]=dict(family=family(file),symbols=len(rows),pages=module_pages,
            source_sha256=hashlib.sha256(paths[file].read_text(encoding='utf-8-sig').encode('utf-8')).hexdigest())
    index=dict(schema='aurora.skeleton-navigation.v1',page_max_bytes=PAGE_BYTES,modules=modules,pages=pages,
        limitations=['All registered definitions including nested/conditional definitions; no lambda symbol identity.',
          'Lexical call/return hints exclude nested bodies; receiver aliases and cross-module/dynamic calls remain unresolved.',
          'Signatures may abbreviate long defaults/annotations; open the exact source range.',
          'Prefix families aid navigation; curated workflow maps and source own authority/availability.'])
    write('runtime/skeleton-index.json',(json.dumps(index,indent=2,sort_keys=True)+'\n').encode())
    top=['# Aurora skeleton navigation','',
         'Choose a family, then a module page. Every symbol page is at most32 KiB. '
         'The original runtime/UI/helper JSONL files remain complete search views; do not load all pages by default.','',
         '| Family | Modules / definitions |','| --- | --- |']
    for group,label in GROUPS.items():
        selected=[(name,m) for name,m in modules.items() if m['family']==group]
        if not selected:continue
        page=f'skeleton-{group}.md';top.append(f'| [{label}]({page}) | {len(selected)} / {sum(m["symbols"] for _,m in selected)} |')
        lines=[f'# {label}','', '[All families](skeleton-navigation.md) · Prefix grouping is advisory; use source and workflow contracts for authority.','',
               '| Module | Definitions | Bounded record pages |','| --- | --- | --- |']
        for name,m in selected:
            links=' · '.join(f'[{i}]({Path(p).name})' for i,p in enumerate(m['pages'],1)) or 'No definitions'
            lines.append(f'| `{name}` | {m["symbols"]} | {links} |')
        write('runtime/'+page,('\n'.join(lines)+'\n').encode())
    top+=['','Machine index: [skeleton-index.json](skeleton-index.json) (larger; query by module).',
          'Search complete views: [runtime](runtime-function-skeleton.jsonl), [helpers](control-plane-function-skeleton.jsonl), [Control Panel](../ui/ui-function-skeleton.jsonl).','',
          'Source/record hashes and page sizes are verified by the repository reference generator. '
          'Records describe static definitions, not runtime availability or permission. '
          'Unresolved calls, optional branches and callbacks require a targeted source read.']
    write('runtime/skeleton-navigation.md',('\n'.join(top)+'\n').encode())
    return outputs


def lookup(reference_root,module,query='',offset=0,limit=10):
    """Read only the selected module's validated pages; return a bounded result page."""
    if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=50:raise ValueError('Use offset>=0 and limit1..50.')
    root=Path(reference_root).resolve();index=json.loads((root/'runtime/skeleton-index.json').read_text(encoding='utf-8'))
    selected=index['modules'][module];matches=[]
    for name in selected['pages']:
        p=(root/name).resolve()
        if p.parent!=root/'runtime' or not p.name.startswith('symbols-'):raise ValueError('Invalid symbol page path.')
        metadata=index['pages'][name]
        if p.stat().st_size>PAGE_BYTES:raise ValueError('Oversized symbol page.')
        data=p.read_bytes()
        if len(data)!=metadata['bytes'] or hashlib.sha256(data).hexdigest()!=metadata['sha256']:raise ValueError('Symbol page differs; regenerate references.')
        for line in data.splitlines():
            row=json.loads(line)
            if row['file']!=module:raise ValueError('Foreign symbol page.')
            if query.casefold() in row['qualname'].casefold():matches.append(row)
    # Response has a separate byte bound; a large record still fits one page.
    result=[];size=0
    for row in matches[offset:offset+limit]:
        wire=json.dumps(row).encode()
        if result and size+len(wire)>PAGE_BYTES:break
        result.append(row);size+=len(wire)
    end=offset+len(result)
    return dict(module=module,source_sha256=selected['source_sha256'],source_freshness='run reference --check before relying on line anchors',
                total_matches=len(matches),offset=offset,next_offset=end if end<len(matches) else None,records=result)


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(description='Bounded source-symbol lookup; no runtime execution.')
    p.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[2]);p.add_argument('--module',required=True)
    p.add_argument('--query',default='');p.add_argument('--offset',type=int,default=0);p.add_argument('--limit',type=int,default=10)
    a=p.parse_args();print(json.dumps(lookup(a.root/'aurora_reference_maps',a.module,a.query,a.offset,a.limit),indent=2))
