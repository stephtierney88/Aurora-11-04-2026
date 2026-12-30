"""Typed, bounded source selection for one operator-created temporary reviewer.

The descriptor lives with the parent. Only the selected child context, objective,
rebased preferences and an ordinary own-history reader policy enter the child.
"""
from copy import deepcopy
from pathlib import Path
import re

from aurora_chat_catalog import ChatCatalogBlocked, ID, DIGEST, _request_id, _title
from aurora_chat_context import context_reference, normalize_context, MAX_CONFIG_BYTES
from aurora_chat_history import MARKER
from aurora_chat_inputs import checked_plan
from aurora_chat_reader_policy import history_reader_policy, reader_task, checked_reader_task
from aurora_chat_settings import ChatSettings, digest, normalized_overrides
from aurora_execution_history import canonical, ordinary
from aurora_input_recovery import identity_key

SCHEMA = 'aurora.temporary-worker.v1'
PROFILE = 'selected_context_reader'
WORKER_ID = re.compile(r'worker-[0-9a-f]{64}\Z')
TEXT_KINDS = frozenset(('chat_input_original', 'chat_response_original', 'chat_reader_final', 'chat_workspace_final'))


def worker_spec(*, client_id, request_id, objective, title='Temporary reviewer', context_reference=None,
                excerpts=(), overrides=None, limits=None, lifetime_seconds=900):
    """Convenience builder. The wire form always supplies the entire closed descriptor."""
    if not isinstance(excerpts, (tuple, list)):
        raise ValueError('Supply a list of exact original ranges.')
    return checked_spec(dict(client_id=client_id, request_id=request_id, title=title, objective=objective,
                             context_reference=context_reference, excerpts=list(excerpts),
                             overrides={} if overrides is None else overrides,
                             limits={} if limits is None else limits, lifetime_seconds=lifetime_seconds))


def checked_spec(value):
    fields = {'client_id','request_id','title','objective','context_reference','excerpts',
              'overrides','limits','lifetime_seconds'}
    if type(value) is not dict or set(value) != fields:
        raise ValueError('Supply only the exact temporary reviewer fields.')
    _request_id(value['client_id'])
    _request_id(value['request_id'])
    _title(value['title'])
    text = value['objective']
    if type(text) is not str or not text.strip() or len(text) > 4096:
        raise ValueError('Give the reviewer a nonempty objective of at most 4096 characters.')
    text.encode('utf-8')
    lifetime = value['lifetime_seconds']
    if type(lifetime) is not int or not 1 <= lifetime <= 3600:
        raise ValueError('Choose an eligibility period of 1 to 3600 seconds.')
    if value['context_reference'] is not None:
        context_reference(value['context_reference'])
    if type(value['excerpts']) is not list or len(value['excerpts']) > 8:
        raise ValueError('Select up to 8 exact message excerpts.')
    selected = set()
    for part in value['excerpts']:
        if (type(part) is not dict or set(part) != {'event_id','event_hash','offset','length'}
                or type(part['event_id']) is not str or not re.fullmatch(r'h-[0-9a-f]{64}', part['event_id'])
                or type(part['event_hash']) is not str or not DIGEST.fullmatch(part['event_hash'])
                or type(part['offset']) is not int or not 0 <= part['offset'] < 2**31
                or type(part['length']) is not int or not 1 <= part['length'] <= 2048):
            raise ValueError('Each excerpt needs a message ID, hash, offset and exact length from 1 to 2048.')
        key = canonical(part)
        if key in selected:
            raise ValueError('A message range was selected twice.')
        selected.add(key)
    if type(value['limits']) is not dict:
        raise ValueError('Supply a dictionary of reviewer limits.')
    history_reader_policy(limits=value['limits'])
    spec = deepcopy(value)
    spec['overrides'] = normalized_overrides(spec['overrides'])
    if len(canonical(spec)) > 24576:
        raise ValueError('The reviewer selection exceeds the 24 KiB operator envelope.')
    return spec


def worker_key(catalog_id, parent_id, spec):
    if type(parent_id) is not str or not ID.fullmatch(parent_id):
        raise ValueError('Choose an exact parent Chat.')
    return 'worker-' + digest([SCHEMA, catalog_id, parent_id, spec['client_id'], spec['request_id']])


def child_request(worker_id):
    return 'tw-child-' + worker_id[7:]


def context_request(worker_id):
    return 'tw-context-' + worker_id[7:]


def input_identity(worker_id):
    return dict(client_id='aurora_temporary_reviewer', request_id=worker_id,
                message_id='tw-input-' + worker_id[7:])


def select_material(catalog, parent, spec):
    """Read only explicitly selected, exact historical text. Never create a missing source."""
    config = dict(instructions='', references=[])
    source = spec['context_reference']
    manifest = dict(context_reference=source, context_sha256=None, excerpts=[])
    if source is None and not spec['excerpts']:
        return config, manifest
    root = Path(parent['metadata']['slots']['history']['path'])
    if not (root / MARKER).exists():
        raise ValueError('Selected parent evidence is missing. No replacement was chosen.')
    ordinary(root / MARKER)
    ordinary(root / 'transcript.sqlite3')
    history = catalog.open_history(parent['chat_id'])
    try:
        if source is not None:
            config = history.read_context(source)['config']
            manifest['context_sha256'] = digest(config)
        for part in spec['excerpts']:
            args = part['event_id'], part['event_hash']
            kind = history.read(*args)['kind']
            if kind not in TEXT_KINDS:
                raise ValueError('Select a message or final answer, not a raw command or metadata event.')
            view = history.read_excerpt(*args, offset=part['offset'], limit=part['length'])
            text = view['text']
            if len(text) != part['length'] or not text.strip():
                raise ValueError('Selected range is empty or exceeds the original. Select an exact text range.')
            config['references'].append(dict(label=f"{kind} {part['event_id']} [{part['offset']}:{part['offset']+len(text)}]", text=text))
            manifest['excerpts'].append(dict(part, kind=kind, role='reference', text_sha256=digest(text),
                total_chars=view['total_chars'], omitted_before=view['omitted_before'], omitted_after=view['omitted_after']))
    except KeyError as exc:
        raise ValueError('Selected parent original is missing or belongs to another Chat.') from exc
    size, count = len(canonical(config)), len(config['references'])
    if count > 8 or size > MAX_CONFIG_BYTES:
        raise ValueError(f'Selection has {count}/8 references and {size}/{MAX_CONFIG_BYTES} bytes. Nothing was truncated.')
    return normalize_context(config), manifest


def child_defaults(material):
    return dict(inherited_values={k: v['value'] for k, v in material['parent_effective'].items()},
                inherited_version=material['parent_plan_sha256'], request_overrides=material['spec']['overrides'])


def build_material(catalog, parent, spec, parent_plan):
    """Preview uses the initial settings version. Setup must verify it again on the real child."""
    parent_id = parent['chat_id']
    cid = parent['catalog_id']
    worker_id = worker_key(cid, parent_id, spec)
    child_id = catalog._chat_id(child_request(worker_id))
    scope = dict(catalog_id=cid, chat_id=child_id)
    view = parent_plan.to_dict()
    if (view['catalog_id'], view['chat_id']) != (cid, parent_id) or view['request_overrides']:
        raise ValueError('Use the selected parent Chat plan without a request override.')
    if view['settings_version'] != catalog.settings.inspect(parent_id)['version']:
        raise ChatCatalogBlocked('The parent settings changed during preparation.')
    config, sources = select_material(catalog, parent, spec)
    data = dict(schema=SCHEMA, profile=PROFILE, depth=1, parent_id=parent_id, child_id=child_id,
                catalog_id=cid, worker_id=worker_id, spec=spec, sources=sources, config=config,
                config_sha256=digest(config), parent_plan_sha256=parent_plan.sha256,
                parent_effective=view['effective'], parent_settings_version=view['settings_version'])
    plan = ChatSettings.initial_plan(cid, child_id, **child_defaults(data))
    verified = checked_plan(plan.to_dict(), scope)
    from aurora_chat_settings import validate_new_effort
    validate_new_effort(verified['effective'])
    if not {'model.text','model.transport','auth.subscription_policy'} <= verified['effective'].keys():
        raise ValueError('Freeze the text model, transport and subscription policy before creating a reviewer.')
    policy = history_reader_policy(limits=spec['limits'])
    identity = input_identity(worker_id)
    task = checked_reader_task(reader_task(scope, identity, policy), scope, identity, verified)
    data.update(child_plan_sha256=plan.sha256, entry_id=identity_key(identity), reader_task=task)
    if len(canonical(data)) > 64000:
        raise ValueError('Reviewer material exceeds the bounded declaration size. Reduce the selection.')
    return data, verified
