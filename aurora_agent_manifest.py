"""Optional agent declarations and read-only isolation preflight; no activation.

Known peer/reserved-root coverage only. Preview never acquires a lease, opens
credentials, creates directories, changes singleton paths or starts a worker.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re

from aurora_execution_history import HistoryError, ordinary
from aurora_worker_admission import identifier

SCHEMA = 'aurora.agent-manifest.v1'
MAX_BYTES = 16384
MAX_PEERS = 32
MAX_RESOURCES = 32
FIELDS = {'schema', 'agent_id', 'project_id', 'environment_id', 'private_root', 'billing', 'shared_resources'}
RESERVED_NAMES = re.compile(r'(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?\Z', re.I)
ALIAS = re.compile(r'[a-z][a-z0-9_-]{0,63}\Z')


class ManifestPathError(ValueError):
    """Local path metadata is unsafe or unavailable; no content was inspected."""


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate manifest fields are not accepted.')
        result[key] = value
    return result


def _root(value):
    """Canonical local native path; reject ambiguous/device/network spellings."""
    if not isinstance(value, str) or not 1 <= len(value) <= 1024 or any(ord(c) < 32 for c in value):
        raise ValueError('private_root requires a bounded absolute local directory path.')
    try:
        value.encode('utf-8')
    except UnicodeError as error:
        raise ValueError('private_root must contain valid Unicode text.') from error
    path = Path(value)
    if not path.is_absolute() or path == Path(path.anchor):
        raise ValueError('Use an absolute private subdirectory, not a drive/filesystem root.')
    if os.name == 'nt':
        if not re.fullmatch(r'[A-Za-z]:', path.drive):
            raise ValueError('Network and device paths are not supported by this local preview.')
        components = re.split(r'[\\/]', value[3:])
        if any(':' in p or '~' in p or any(c in p for c in '<>"|?*') or
               p.endswith((' ', '.')) or RESERVED_NAMES.fullmatch(p) for p in components):
            raise ValueError('Use unambiguous ordinary directory names; no device, stream or short-path aliases.')
    else:
        components = value.split('/')
    if len(components) > 64 or any(p in {'.', '..'} for p in components):
        raise ValueError('Parent/dot traversal and excessively deep paths are not accepted.')
    return Path(os.path.normcase(os.path.abspath(value)))


def _billing(value):
    if type(value) is not dict or value.keys() != {'provider', 'route', 'credential_ref'}:
        raise ValueError('Billing requires provider, route and a credential reference only.')
    provider, route, reference = value['provider'], value['route'], value['credential_ref']
    if provider == 'none' and route == 'offline' and reference is None:
        return
    if provider != 'openai' or route not in {'api_key', 'chatgpt_subscription'} or not isinstance(reference, str):
        raise ValueError('Choose explicit offline, OpenAI API-key or ChatGPT-subscription routing; no fallback route.')
    prefix = 'api-key:' if route == 'api_key' else 'oauth-session:'
    alias = reference.removeprefix(prefix)
    if not reference.startswith(prefix) or not ALIAS.fullmatch(alias) or alias.startswith(('sk-', 'eyj', 'bearer')):
        raise ValueError('credential_ref must name a local alias for the selected route, never contain credentials.')


def parse_agent_manifest(raw):
    """Parse strict bounded JSON into detached metadata, without filesystem I/O."""
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_BYTES:
        raise ValueError('Agent manifests must be UTF-8 JSON bytes, at most 16 KiB.')
    try:
        value = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_unique_object)
        if type(value) is not dict or value.keys() != FIELDS or value['schema'] != SCHEMA:
            raise ValueError('Unknown agent manifest schema or fields.')
        for name in ('agent_id', 'project_id', 'environment_id'):
            identifier(value[name], name)
        _root(value['private_root'])
        _billing(value['billing'])
        resources = value['shared_resources']
        if type(resources) is not list or len(resources) > MAX_RESOURCES:
            raise ValueError('Declare at most 32 shared resources.')
        seen = set()
        for resource in resources:
            if type(resource) is not dict or resource.keys() != {'resource_id', 'access'}:
                raise ValueError('Shared resources require exact resource_id and access fields.')
            identifier(resource['resource_id'], 'resource_id')
            if resource['resource_id'] in seen or resource['access'] not in ('read', 'write'):
                raise ValueError('Resource IDs must be unique, with read or write intent.')
            seen.add(resource['resource_id'])
        return value
    except (UnicodeError, RecursionError, TypeError) as error:
        raise ValueError('Invalid bounded agent manifest.') from error


def _overlap(left, right):
    return left == right or left in right.parents or right in left.parents


def _inspect_root(path, check, *, children=True):
    """Inspect only ancestors and known child roots; never scan contents or write."""
    check()
    if os.name == 'nt':
        import ctypes
        # Drive-letter mappings may still be remote. Avoid network metadata I/O.
        if ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(path.anchor)) not in (2, 3, 6):
            raise ManifestPathError()
    existing = False
    for parent in reversed((path, *path.parents)):
        check()
        try:
            ordinary(parent, directory=True)
            if parent == path:
                existing = True
        except FileNotFoundError:
            pass
        except (OSError, HistoryError) as error:
            raise ManifestPathError() from error
    # Do not let a preexisting child silently redirect a future state/queue writer.
    for name in ('state', 'queue', 'artifacts') if children else ():
        check()
        try:
            ordinary(path / name, directory=True)
        except FileNotFoundError:
            pass
        except (OSError, HistoryError) as error:
            raise ManifestPathError() from error
    check()
    try:
        # Resolve existing ancestors (including local drive aliases) without
        # accepting symlink/junction redirects rejected by the checks above.
        resolved = Path(os.path.normcase(str(path.resolve(strict=False))))
    except (OSError, RuntimeError) as error:
        raise ManifestPathError() from error
    return existing, resolved


def preview_agent_manifest(raw, *, peers=(), reserved_roots=(), check=lambda: None):
    """Compare supplied agent declarations/roots; compatibility is not authority."""
    if type(peers) not in (list, tuple) or len(peers) > MAX_PEERS:
        raise ValueError('Supply at most 32 peer manifest byte strings.')
    if type(reserved_roots) not in (list, tuple) or len(reserved_roots) > MAX_PEERS:
        raise ValueError('Supply at most 32 reserved local roots, including shared admission/runtime paths.')
    check()
    candidate = parse_agent_manifest(raw)
    root = _root(candidate['private_root'])
    other = []
    seen = set()
    for peer_raw in peers:
        check()
        peer = parse_agent_manifest(peer_raw)
        if peer['agent_id'] in seen:
            raise ValueError('Peer declarations must have distinct agent IDs.')
        seen.add(peer['agent_id'])
        other.append((peer, _root(peer['private_root'])))
    protected = [_root(p) for p in reserved_roots]
    conflicts, warnings = [], []
    def issue(target, code, **details):
        target.append(dict(code=code, **details))
    existing = None
    paths = [('candidate', root, True), *((p['agent_id'], r, True) for p, r in other),
             *((f'reserved-{i}', p, False) for i, p in enumerate(protected))]
    resolved = []
    for index, (label, path, children) in enumerate(paths):
        try:
            present, physical = _inspect_root(path, check, children=children)
            if index == 0:
                existing = present
            resolved.append(physical)
        except ManifestPathError:
            issue(conflicts, 'path_metadata_unavailable_or_unsafe', source=label)
            resolved.append(path)
    root = resolved[0]
    other = [(p, resolved[i+1]) for i, (p, _) in enumerate(other)]
    protected = resolved[1+len(other):]
    for peer, peer_root in other:
        agent = peer['agent_id']
        if candidate['agent_id'] == agent:
            issue(conflicts, 'agent_id_already_declared', agent_id=agent)
        if _overlap(root, peer_root):
            issue(conflicts, 'private_roots_overlap', agent_id=agent)
        if candidate['environment_id'] == peer['environment_id']:
            issue(warnings, 'shared_environment_requires_input_owner', agent_id=agent)
        if candidate['billing']['credential_ref'] is not None and candidate['billing'] == peer['billing']:
            issue(warnings, 'shared_credential_requires_broker_and_usage_coordination', agent_id=agent)
        resources = {r['resource_id']: r['access'] for r in peer['shared_resources']}
        for resource in candidate['shared_resources']:
            if resource['resource_id'] in resources and 'write' in (resource['access'], resources[resource['resource_id']]):
                issue(warnings, 'shared_write_requires_coordination', agent_id=agent, resource_id=resource['resource_id'])
    for i, path in enumerate(protected):
        if _overlap(root, path):
            issue(conflicts, 'private_root_overlaps_reserved_root', reserved_index=i)
    if existing:
        issue(warnings, 'existing_directory_ownership_not_checked')
    check()
    return dict(schema='aurora.agent-manifest-preview.v1', status='blocked' if conflicts else 'compatible',
                manifest=candidate, source_sha256=hashlib.sha256(raw).hexdigest(),
                paths={name: str(root / name) for name in ('state', 'queue', 'artifacts')},
                conflicts=conflicts, warnings=warnings, coverage='supplied_peers_and_reserved_roots_only',
                provider_access='not_checked', ownership='not_acquired', execution_authority='not_granted',
                contents='not_read', directories_created=False)
