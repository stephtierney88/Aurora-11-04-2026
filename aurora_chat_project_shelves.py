"""Named shelves within one operator catalog. Durable plans contain no reference bodies.

The ordinary Chat which curates a shelf owns revisions. Members can discover only
the published subset. An unresolved admission suspends availability. Never use a
Chat title, filesystem location or agent identity as membership.
"""
from copy import deepcopy
import json
import os
import re

from aurora_chat_catalog import (ChatCatalogBlocked, CLIENT_ID, ID, MAX_JOURNAL_BYTES,
                                 MAX_RECORD_BYTES, _request_id, _title)
from aurora_chat_context import context_reference
from aurora_chat_settings import digest
from aurora_control_plane import control_plane_paths, mutation_admission_id
from aurora_environment_lab import utc_now
from aurora_execution_history import canonical, ordinary
from aurora_input_recovery import is_digest


SCHEMA = 'aurora.chat-project-shelf.v1'
SAVE = 'SAVE_PROJECT_SHELF'
RECEIPT = 'aurora.project-shelf-receipt.v1'
SHELF_ID = re.compile(r'ps-([0-9a-f]{32})-[0-9a-f]{24}\Z')
MAX_MEMBERS = 16
MAX_ITEMS = 8
MAX_WRITES = 128
MAX_PAGE = 20
MAX_PRIORITY = 9
PLAN_FIELDS = {'shelf_id','expected_version','name','members','items','withdraw'}
ITEM_FIELDS = {'source_chat_id','source_reference','reference_index','priority','exclude'}
NOTICE = ('Saving a project shelf adds catalog records that require a shelf-aware Aurora build. '
          'Earlier builds refuse to open this catalog. Existing copies remain in their Chats.')


def curator(shelf_id):
    match = SHELF_ID.fullmatch(shelf_id) if type(shelf_id) is str else None
    if not match:
        raise ValueError('Choose an exact project shelf ID.')
    return 'chat-' + match[1]


def new_id(scope, request):
    return 'ps-' + scope['chat_id'][5:] + '-' + digest([SCHEMA,scope,_request_id(request)])[:24]


def _chat(value):
    if type(value) is not str or not ID.fullmatch(value):
        raise ValueError('Choose an ordinary Chat from this catalog.')
    return value


def _members(values):
    if (type(values) is not list or len(values)>MAX_MEMBERS or
            len({_chat(x) for x in values})!=len(values)):
        raise ValueError('Select up to sixteen distinct member Chats.')
    return values


def checked_plan(value, owner):
    """A complete replacement. Null identity and version mean first publication."""
    _chat(owner)
    if type(value) is not dict or set(value)!=PLAN_FIELDS or type(value['withdraw']) is not bool:
        raise ValueError('Supply the complete shelf plan and an explicit withdrawal choice.')
    if value['shelf_id'] is None:
        if value['expected_version'] is not None or value['withdraw']:
            raise ValueError('A new shelf requires an empty prior version and a publication.')
    elif curator(value['shelf_id'])!=owner or not is_digest(value['expected_version']):
        raise ValueError('Only the original curator can revise the observed shelf.')
    try:
        valid_name = len(_title(value['name']))<=80
    except ValueError:
        valid_name = False
    if not valid_name:
        raise ValueError('Enter a shelf name of 1 to 80 characters without control characters.')
    members = _members(value['members'])
    if owner in members:
        raise ValueError('The curator already belongs to this shelf.')
    items = value['items']
    if type(items) is not list or len(items)>MAX_ITEMS:
        raise ValueError('Choose up to eight saved text references.')
    if value['withdraw']:
        if items or members:
            raise ValueError('Withdrawing clears the entire publication and member list.')
    elif not items:
        raise ValueError('Choose at least one saved text reference.')
    seen, versions = set(), {}
    for item in items:
        if type(item) is not dict or set(item)!=ITEM_FIELDS:
            raise ValueError('A shelf entry requires an exact saved reference, priority and exclusions.')
        chat = _chat(item['source_chat_id'])
        if chat!=owner and chat not in members:
            raise ValueError('Every source Chat must belong to this project.')
        ref = context_reference(item['source_reference'])
        if versions.setdefault(chat,ref)!=ref:
            raise ValueError('Select the same saved revision for all items from one Chat.')
        index = item['reference_index']
        if type(index) is not int or not 0<=index<MAX_ITEMS or (chat,index) in seen:
            raise ValueError('Use distinct saved references numbered 0 to 7 within each source.')
        seen.add((chat,index))
        if type(item['priority']) is not int or not 0<=item['priority']<=MAX_PRIORITY:
            raise ValueError('Priority must be a whole number from 0 to 9.')
        if not set(_members(item['exclude'])).issubset(members):
            raise ValueError('Exclude only selected member Chats.')
    return deepcopy(value)


def version(scope, shelf_id, revision, plan):
    return digest([SCHEMA,scope,shelf_id,revision,plan])


def _command(scope, request, plan, review):
    return canonical([SCHEMA,scope,request,plan,review]).decode('utf-8')


def validate_admission(catalog, row):
    if (not catalog.allow_settings or row.get('replay_attempted') is not False or
            not isinstance(row.get('message_id'),str) or not SHELF_ID.fullmatch(row['message_id'])):
        raise ChatCatalogBlocked('Project shelf admission needs enabled settings and an exact shelf identity.')


def validate_terminal(catalog, envelope, row):
    """Correlate each terminal with its one reservation, including the full plan."""
    a, r = row['admission'], envelope.get('receipt')
    shelf_id = a['message_id']
    scope = dict(catalog_id=catalog._marker['catalog_id'],chat_id=curator(shelf_id))
    fields = {'schema','scope','request_id','client_id','status','terminal','command_digest',
              'mutation_admission_id','message_id','plan','review_sha256','revision','version',
              'runtime_activation','replay_attempted','recorded_at'}
    if (row['receipt'] is not None or type(r) is not dict or set(r)!=fields or
            r['schema']!=RECEIPT or r['scope']!=scope or r['client_id']!=CLIENT_ID or
            r['message_id']!=shelf_id or envelope.get('message_id')!=shelf_id or
            r['request_id']!=a['request_id'] or r['mutation_admission_id']!=a['admission_id'] or
            r['command_digest']!=a['command_digest'] or envelope['command_digest']!=a['command_digest'] or
            r['terminal'] is not True or r['runtime_activation'] is not False or
            r['replay_attempted'] is not False or envelope.get('replay_attempted') is not False or
            type(r['revision']) is not int or r['revision']<1 or not is_digest(r['review_sha256']) or
            type(r['recorded_at']) is not str or not r['recorded_at']):
        raise ChatCatalogBlocked('Uncorrelated project shelf receipt.')
    plan = checked_plan(r['plan'],scope['chat_id'])
    status = 'shelf_withdrawn' if plan['withdraw'] else 'shelf_saved'
    if (r['status']!=status or envelope.get('status')!=status or
            (plan['shelf_id'] or new_id(scope,r['request_id']))!=shelf_id or
            digest([SCHEMA,scope,r['request_id'],plan,r['review_sha256']])!=a['command_digest'] or
            r['version']!=version(scope,shelf_id,r['revision'],plan)):
        raise ChatCatalogBlocked('The project shelf plan differs from its admission or result.')


def require_chat(catalog, chat, rows=None):
    row = (catalog._rows if rows is None else rows).get(_chat(chat))
    if (not catalog.allow_settings or not row or row['status']!='created' or
            chat in catalog._managed):
        raise ChatCatalogBlocked('Choose a confirmed ordinary Chat in the current catalog.')
    return row


def replay(catalog, rows, journal):
    """Rebuild membership only from checked catalog evidence, never from titles."""
    shelves = {}
    for key,row in journal.items():
        admission = row['admission']
        if admission['command_name']!=SAVE:
            continue
        shelf_id = admission['message_id']
        owner = curator(shelf_id)
        require_chat(catalog,owner,rows)
        prior = shelves.get(shelf_id)
        if prior and prior['pending']:
            raise ChatCatalogBlocked('Project publication follows an unresolved admission.')
        last = prior['last'] if prior else None
        receipt = row['receipt']
        if receipt:
            plan = receipt['plan']
            if (plan['expected_version']!=(last['version'] if last else None) or
                    bool(plan['shelf_id'])!=bool(last) or receipt['revision']!=(last['revision']+1 if last else 1)):
                raise ChatCatalogBlocked('Broken project shelf revision chain.')
            if plan['withdraw']:
                if not last or last['plan']['withdraw']:
                    raise ChatCatalogBlocked('A withdrawal needs an active publication.')
            else:
                catalog._project_publications += 1
            for chat in plan['members']:
                require_chat(catalog,chat,rows)
            catalog._project_versions[receipt['version']] = receipt
            last = receipt
        elif not last and new_id(dict(catalog_id=catalog._marker['catalog_id'],chat_id=owner),key)!=shelf_id:
            raise ChatCatalogBlocked('Unmatched project shelf reservation.')
        elif not last or last['plan']['withdraw']:
            catalog._project_publications += 1
        if catalog._project_publications>MAX_WRITES:
            raise ChatCatalogBlocked('Too many project shelf publications.')
        shelves[shelf_id] = dict(last=last,pending=None if receipt else key)
    return shelves


def capacity(catalog, plan):
    """Reserve room for both durable envelopes before admission. No journal eviction."""
    if catalog._project_writes>=MAX_WRITES*2 or (
            not plan['withdraw'] and catalog._project_publications>=MAX_WRITES):
        return 'publication_limit'
    path = control_plane_paths(catalog.root)['mutation_log']
    used = ordinary(path).st_size if os.path.lexists(path) else 0
    # All other fields have fixed or bounded ASCII sizes. Include the two
    # JSONL envelopes, repeated request identifiers and future clock padding.
    needed = len(json.dumps(plan,ensure_ascii=True).encode('ascii'))+6144
    # Leave space for one later small withdrawal of each visible shelf.
    # Other catalog operations still share the journal and may consume space.
    active = sum(not s['pending'] and not s['last']['plan']['withdraw']
                 for s in catalog._projects.values())
    headroom = 0 if plan['withdraw'] else 4096*(active+1)
    if needed>MAX_RECORD_BYTES or used+needed+headroom>MAX_JOURNAL_BYTES:
        return 'journal_capacity'
    return None


def prior_save(catalog, scope, request, plan, review):
    """Look up an exact intent even after source changes or a controller restart."""
    row = catalog._journal.inspect_entry(client_id=CLIENT_ID,request_id=request)
    if not row:
        return 'not_admitted',None
    a = row['admission']
    if (a['command_name']!=SAVE or a['message_id']!=(plan['shelf_id'] or new_id(scope,request)) or
            a['command_digest']!=digest([SCHEMA,scope,request,plan,review])):
        return 'different_intent',None
    receipt = row['terminal_receipt']
    return ('confirmed' if receipt else 'pending'),deepcopy(receipt)


def publish(catalog, scope, preview, token):
    """Under the catalog lock, append exactly one reviewed publication or fault closed."""
    request, plan = preview['request_id'],preview['plan']
    shelf_id,review = preview['shelf_id'],preview['review_sha256']
    if capacity(catalog,plan):
        raise ChatCatalogBlocked('The catalog has no room for a new shelf publication.')
    command = _command(scope,request,plan,review)
    token.check()
    try:
        decision = catalog._journal.reserve(command,client_id=CLIENT_ID,request_id=request,
            message_id=shelf_id,command_name=SAVE)
        if decision['decision']!='admitted':
            raise ChatCatalogBlocked('Shelf admission changed. Inspect the original request.')
        receipt = dict(schema=RECEIPT,scope=deepcopy(scope),request_id=request,client_id=CLIENT_ID,
            status='shelf_withdrawn' if plan['withdraw'] else 'shelf_saved',terminal=True,
            command_digest=decision['command_digest'],mutation_admission_id=mutation_admission_id(CLIENT_ID,request),
            message_id=shelf_id,plan=deepcopy(plan),review_sha256=review,revision=preview['revision'],
            version=preview['version'],runtime_activation=False,replay_attempted=False,recorded_at=utc_now())
        token.check()
        if not catalog._journal.record_terminal(receipt):
            raise ChatCatalogBlocked('Unconfirmed project shelf publication. Inspect before acting.')
        catalog._refresh()
        if catalog._projects[shelf_id]['last']!=receipt:
            raise ChatCatalogBlocked('Shelf receipt verification failed.')
        return receipt
    except BaseException:
        catalog._faulted=True
        raise
