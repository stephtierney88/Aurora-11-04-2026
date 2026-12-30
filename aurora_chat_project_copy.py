"""Explicit project reference copies. Destination context history owns every commit."""
from copy import deepcopy

from aurora_chat_catalog import _request_id
from aurora_chat_context import context_reference, normalize_context
from aurora_chat_context_sharing import (checked_indexes, review_merge, validate_changes,
    _result, _saved, _snapshot)
from aurora_chat_project_shelves import curator
from aurora_chat_project_references import resolve_items, selected
from aurora_input_recovery import is_digest


SCHEMA = 'aurora.chat-project-copy.v1'


def checked_project_copy(plan):
    if type(plan) is not dict or set(plan)!={'shelf_id','shelf_version','target_version','include','replace'}:
        raise ValueError('Select the published project shelf, destination version and exact entries.')
    curator(plan['shelf_id'])
    if not is_digest(plan['shelf_version']) or not is_digest(plan['target_version']):
        raise ValueError('Use the current project publication and destination version.')
    return checked_indexes(plan)


def validate_project_copy(catalog, scope, before, payload):
    """Replay only historical membership and local changes. A withdrawal preserves earlier receipts."""
    r = payload['reference_copy']
    if (catalog is None or not isinstance(r,dict) or r.get('schema')!=SCHEMA or
            set(r)!={'schema','plan','review_sha256','source_revision','origins','changes'}):
        raise ValueError('Invalid saved project copy record.')
    plan = checked_project_copy(r['plan'])
    receipt = catalog._project_versions.get(plan['shelf_version'])
    if (not receipt or receipt['scope']['catalog_id']!=scope['catalog_id'] or
            receipt['message_id']!=plan['shelf_id'] or type(r['source_revision']) is not int or
            receipt['revision']!=r['source_revision'] or not is_digest(r['review_sha256']) or
            plan['target_version']!=payload['expected_version'] or
            any(type(r[k]) is not list or len(r[k])!=len(plan['include']) for k in ('origins','changes'))):
        raise ValueError('Project copy lacks its exact historical publication or destination.')
    saved = receipt['plan']
    chat = scope['chat_id']
    if saved['withdraw'] or (chat!=receipt['scope']['chat_id'] and chat not in saved['members']):
        raise ValueError('Destination was outside the confirmed project.')
    for pos,origin in zip(plan['include'],r['origins']):
        if pos>=len(saved['items']):
            raise ValueError('Missing published reference.')
        item = saved['items'][pos]
        if (chat in item['exclude'] or type(origin) is not dict or
                set(origin)!={'source_chat_id','source_revision','source_reference','reference_index'} or
                type(origin['source_revision']) is not int or origin['source_revision']<1 or
                type(origin['reference_index']) is not int or
                any(origin[k]!=item[k] for k in ('source_chat_id','source_reference','reference_index'))):
            raise ValueError('Saved reference differs from its historical selection.')
        context_reference(origin['source_reference'])
    validate_changes(before,payload['config'],plan,r['changes'])


def project_lineage(record, index):
    for pos,(change,source) in enumerate(zip(record['changes'],record['origins'])):
        if change['target_index']==index and change['action'] in ('append','replace'):
            plan = record['plan']
            return dict(copied_from=dict(chat_id=source['source_chat_id'],
                revision=source['source_revision'],reference=deepcopy(source['source_reference']),
                reference_index=source['reference_index'],sha256=change['sha256'],action=change['action'],
                shelf_id=plan['shelf_id'],shelf_version=plan['shelf_version'],
                shelf_revision=record['source_revision'],shelf_index=plan['include'][pos]))
    return {}


def project_copy(catalog, scope, action, fields, controller, token):
    """Hold the owner lock from exact intent lookup through context publication."""
    chat = scope['chat_id']
    plan = checked_project_copy(fields['project_copy_plan'])
    request = _request_id(fields['request_id'])
    applying = action=='apply_project_copy'
    inspecting = action=='inspect_project_copy'
    target,prior,usage = _snapshot(catalog,chat,request=request)
    token.check()
    common = dict(schema=SCHEMA,scope=scope,request_id=request,plan=plan,
                  selected_for_send=False,runtime_activation=False,queue_changed=False,
                  external_files_read=False)
    if applying or inspecting:
        review = fields['review_sha256']
        if not is_digest(review):
            raise ValueError('Use the exact project copy review digest.')
        common.update(review_sha256=review)
        if prior:
            observed = _saved(catalog.open_history(chat),prior,plan,review,schema=SCHEMA)
            if applying and observed['save_status']!='confirmed':
                raise ValueError('Context request ID reused with different intent.')
            return _result(dict(common,**observed))
        if inspecting:
            return _result(dict(common,save_status='not_recorded',receipt=None,reference=None))
    if prior:
        raise ValueError('Context request ID already used. Inspect the saved receipt.')
    summary,shelf = selected(catalog,chat,plan['shelf_id'],plan['shelf_version'])
    if summary['status']!='active' or any(
            i>=len(shelf['items']) or chat in shelf['items'][i]['exclude'] for i in plan['include']):
        raise ValueError('One or more selected references are unavailable to this Chat.')
    _,offered,origins = resolve_items(catalog,shelf,chat,token,destination=target,include=plan['include'])
    if len(origins)!=len(plan['include']):
        raise ValueError('A published source changed or is unavailable. Review the current project shelf.')
    preview,config,record = review_merge(offered,summary['revision'],target,plan,controller,
        request,usage,schema=SCHEMA,origins=[origins[i] for i in plan['include']])
    if not applying:
        return _result(preview)
    if not preview['copy_available'] or preview['review_sha256']!=review:
        raise ValueError('Resolve conflicts and preview the exact project copy before saving.')
    token.check()
    history = catalog.open_history(chat)
    fresh = history._load()
    catalog._authorize_chat(chat,'context')
    # Re-resolve membership after opening an empty destination. Older committed
    # copies took the duplicate path above and never depend on current access.
    selected(catalog,chat,plan['shelf_id'],plan['shelf_version'])
    token.check()
    saved = history._save_context_revision(fresh,normalize_context(config),expected_version=plan['target_version'],
                                          request_id=request,reference_copy=record)
    view = saved['context']
    return _result(dict(common,save_status='confirmed',receipt=saved['receipt'],
        reference=view['reference'],revision=view['revision'],source_revision=record['source_revision'],
        changes=record['changes']))
