"""Explicit bounded manifest reads; source snapshots, never activation tokens."""
import os
from pathlib import Path
import stat

from aurora_agent_manifest import MAX_BYTES, MAX_PEERS, ManifestPathError, _root, _inspect_root, parse_agent_manifest, preview_agent_manifest
from aurora_environment_lab import utc_now
from aurora_execution_history import ordinary


def _identity(info):
    # Windows Python versions can expose creation time in lstat().st_ctime and
    # change time in fstat().st_ctime. Compare ctime only within the same API.
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def _revision(info):
    return (*_identity(info), info.st_ctime_ns)


def load_agent_manifest_file(path, *, check=lambda: None):
    """Read only a selected local ordinary file; reject changed/oversized sources."""
    check()
    selected = _root(str(path))
    try:
        _inspect_root(selected.parent, check, children=False)
    except ManifestPathError as error:
        raise ValueError('Selected file folder is unsafe, remote or unavailable.') from error
    before = ordinary(selected)
    if not 0 < before.st_size <= MAX_BYTES:
        raise ValueError('Select a manifest JSON file of at most 16 KiB.')
    check()
    with selected.open('rb') as source:
        opened = os.fstat(source.fileno())
        if not stat.S_ISREG(opened.st_mode) or _identity(opened) != _identity(before):
            raise ValueError('Selected source changed before reading; select or preview again.')
        raw = source.read(MAX_BYTES + 1)
        check()
        after = os.fstat(source.fileno())
    if _revision(opened) != _revision(after) or _revision(before) != _revision(ordinary(selected)):
        raise ValueError('Selected source changed while reading; preview again.')
    value = parse_agent_manifest(raw)
    check()
    return dict(path=str(selected), raw=raw, manifest=value, identity=_revision(before), bytes=len(raw))


def preview_agent_manifest_files(candidate, *, peers=(), reserved_roots=(), check=lambda: None):
    """Build a shared-service preview with coherent, explicitly selected sources."""
    if type(peers) not in (list, tuple) or len(peers) > MAX_PEERS:
        raise ValueError('Select at most 32 peer files.')
    if type(reserved_roots) not in (list, tuple) or len(reserved_roots) > MAX_PEERS:
        raise ValueError('Select at most 32 reserved roots.')
    files = [load_agent_manifest_file(path, check=check) for path in (candidate, *peers)]
    result = preview_agent_manifest(files[0]['raw'], peers=[x['raw'] for x in files[1:]],
                                    reserved_roots=reserved_roots, check=check)
    import hashlib
    sources = []
    for i, item in enumerate(files):
        check()
        if _revision(ordinary(Path(item['path']))) != item['identity']:
            raise ValueError('A selected source changed during preflight; preview again.')
        sources.append(dict(role='agent' if i == 0 else 'peer', path=item['path'], bytes=item['bytes'],
                            sha256=hashlib.sha256(item['raw']).hexdigest(), modified_ns=item['identity'][3]))
    return dict(preview=result, sources=sources, reserved_roots=list(reserved_roots), checked_at=utc_now(),
                notice='Historical declaration snapshot only. No agent activated or account verified.')


def manifest_preview_text(value):
    """Readable evidence plus exact identifiers; Raw JSON remains available."""
    if not value:
        return 'Choose a manifest, review the Sources tab, then Preview. Nothing starts automatically.'
    result = value['preview']; manifest = result['manifest']; billing = manifest['billing']
    lines = ['DECLARATION SNAPSHOT · '+result['status'].upper(),
             f"Findings: {len(result['conflicts'])} blocking conflicts; {len(result['warnings'])} warnings (details below).",
             value['notice'],
             'Checked: '+value['checked_at'], '', 'Agent: '+manifest['agent_id'], 'Project: '+manifest['project_id'],
             'Requested environment: '+manifest['environment_id'],
             'Billing route: '+billing['provider']+' / '+billing['route'],
             'Credential alias: '+str(billing['credential_ref'] or 'none'),
             'Account access: NOT CHECKED · ownership: NOT ACQUIRED', '', 'Private directories (not created):']
    lines.extend(name+': '+path for name, path in result['paths'].items())
    for field in ('conflicts', 'warnings'):
        lines.extend(['', field.title()+':'])
        lines.extend(str(i+1)+'. '+row['code'].replace('_', ' ')+
                     (' · '+', '.join(str(k)+'='+str(v) for k,v in row.items() if k!='code') if len(row)>1 else '')
                     for i,row in enumerate(result[field]))
        if not result[field]:lines.append('None found within supplied coverage.')
    lines.extend(['', 'Coverage: selected files and reserved roots only; other live owners are unknown.'])
    for source in value['sources']:
        lines.extend([source['role'].title()+': '+source['path'],
                      f"{source['bytes']} bytes · SHA-256 {source['sha256']}"])
    lines.extend(['Reserved: '+root for root in value['reserved_roots']])
    return '\n'.join(lines)
