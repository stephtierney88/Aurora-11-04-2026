"""Explicit one-way sharing between two ordinary Chats owned by the same operator.

Select reference data only. Preview is inert. A confirmed copy uses the destination
context journal and becomes available there. Prompt selection remains separate.
"""
from copy import deepcopy
import hashlib
import unicodedata

from aurora_chat_catalog import ID, _request_id
from aurora_chat_context import (MAX_CONFIG_BYTES, context_reference, context_view,
                                 normalize_context)
from aurora_execution_history import canonical
from aurora_input_recovery import is_digest


SCHEMA = 'aurora.chat-reference-copy.v1'
MAX_RESULT_BYTES = 32768
READ_ACTIONS = ('shared_references', 'read_shared_reference', 'preview_context_copy',
                'inspect_context_copy')
ACTIONS = (*READ_ACTIONS, 'apply_context_copy')


def _digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def checked_copy_plan(value, target=None):
    """An explicit ordered subset and the collisions the operator allows replacing."""
    if type(value) is not dict or set(value) != {
            'source_chat_id','source_reference','target_version','include','replace'}:
        raise ValueError('Choose the exact source version, destination and references.')
    source = value['source_chat_id']
    if type(source) is not str or not ID.fullmatch(source) or source == target:
        raise ValueError('Choose another ordinary Chat in this catalog.')
    context_reference(value['source_reference'])
    if not is_digest(value['target_version']):
        raise ValueError('An exact destination context version is required.')
    return checked_indexes(value)


def checked_indexes(value):
    '''Validate ordered selection and explicit label replacement for either copy path.'''
    for key in ('include','replace'):
        items = value[key]
        if (type(items) is not list or len(items) > 8 or
                any(type(i) is not int or not 0 <= i < 8 for i in items) or
                len(items) != len(set(items))):
            raise ValueError('Use up to eight distinct reference indexes from 0 to 7.')
    if not value['include'] or not set(value['replace']).issubset(value['include']):
        raise ValueError('Select at least one reference and replace only selected entries.')
    return deepcopy(value)


def _member(i, ref, *, full=False):
    label = ref['label'] if full else ref['label'][:96]
    return dict(index=i, label=label, label_truncated=label!=ref['label'], characters=len(ref['text']),
                utf8_bytes=len(ref['text'].encode('utf-8')), sha256=_digest(ref))


def _metadata(view):
    refs = view['config']['references']
    return dict(scope=deepcopy(view['scope']), revision=view['revision'],
                reference=deepcopy(view['reference']), version=view['version'],
                members=[_member(i,ref) for i,ref in enumerate(refs)])


def _label(ref):
    return unicodedata.normalize('NFKC', ref['label']).strip().casefold()


def _merge(before, offered, plan):
    """Append in selected order, keep destination order and never silently overwrite."""
    config = deepcopy(before)
    refs = config['references']
    slots = {}
    for pos,item in enumerate(refs):
        slots.setdefault(_label(item),[]).append(pos)
    decisions = []
    for index in plan['include']:
        if index >= len(offered):
            raise ValueError('The source does not contain this reference.')
        ref = offered[index]
        positions = slots.get(_label(ref),[])
        equal = next((pos for pos in positions if refs[pos] == ref), None)
        position = None
        if equal is not None:
            position,action = equal,'already_present'
        elif not positions:
            if index in plan['replace']:
                raise ValueError('Replacement needs one matching destination label.')
            position,action = len(refs),'append'
            slots[_label(ref)] = [position]
            refs.append(deepcopy(ref))
        elif len(positions) != 1 or positions[0] >= len(before['references']):
            action = 'ambiguous_label'
        elif any(d['target_index'] == positions[0] for d in decisions):
            action = 'ambiguous_label'
        elif index in plan['replace']:
            position,action = positions[0],'replace'
            refs[position] = deepcopy(ref)
        else:
            position,action = positions[0],'conflict'
        decisions.append(dict(source_index=index, target_index=position,
                              action=action, sha256=_digest(ref)))
    return config,decisions


def _preview(source, target, plan, owner, request, usage):
    if source['reference'] != plan['source_reference']:
        raise ValueError('Source changed. Reload and review the selected references.')
    return review_merge(source['config']['references'],source['revision'],target,plan,owner,request,usage)


def review_merge(offered, source_revision, target, plan, owner, request, usage, *,
                 schema=SCHEMA, origins=None):
    '''One collision, saved-size, capacity and approval calculation for all reference copies.'''
    from aurora_chat_history import MAX_BYTES, MAX_EVENTS, context_revision_payload
    if target['version'] != plan['target_version']:
        raise ValueError('Destination changed. Reload both Chats before copying.')
    before = target['config']
    config,rows = _merge(before,offered,plan)
    previous,proposed = len(canonical(before)),len(canonical(config))
    issues = []
    if any(x['action'] in ('conflict','ambiguous_label') for x in rows):
        issues.append('label_conflict')
    if len(config['references']) > 8:
        issues.append('reference_limit')
    if proposed > MAX_CONFIG_BYTES:
        issues.append('byte_limit')
    if not issues and config == before:
        issues.append('already_present')
    excluded = [i for i in range(len(offered)) if i not in plan['include']]
    # The digest stored on a confirmed revision has a fixed 64-byte length.
    record = dict(schema=schema,plan=plan,review_sha256='0'*64,changes=rows,
                  source_revision=source_revision)
    if origins is not None:
        record['origins'] = deepcopy(origins)
    payload = context_revision_payload(target['scope'],target,config,request,record)
    required = len(canonical(payload))
    if usage[0] >= MAX_EVENTS or required > MAX_BYTES-usage[1]:
        issues.append('history_capacity')
    view = dict(schema=schema, scope=deepcopy(target['scope']), plan=deepcopy(plan),request_id=request,
                source_revision=source_revision, destination_revision=target['revision'],
                destination_reference=deepcopy(target['reference']), changes=rows,
                excluded=excluded, reference_count_before=len(before['references']),
                reference_count_after=len(config['references']), saved_bytes_before=previous,
                saved_bytes_after=proposed, saved_bytes_delta=proposed-previous,
                history_bytes_required=required, history_bytes_available=MAX_BYTES-usage[1],
                history_events_available=MAX_EVENTS-usage[0],
                saved_byte_limit=MAX_CONFIG_BYTES, reference_limit=8,
                issues=issues, copy_available=not issues, instructions_changed=False,
                selected_for_send=False, queue_changed=False, runtime_activation=False,
                external_files_read=False, cost_scope='canonical_saved_config_bytes')
    # A new approval binds this controller. Confirmed duplicates are looked up
    # in the recipient journal even if this controller has since been replaced.
    if origins is not None:
        view['origins'] = deepcopy(origins)
    view['review_sha256'] = _digest([schema,owner,view,_digest(config)])
    record['review_sha256'] = view['review_sha256']
    return view,config,record


def validate_copy_record(scope, before, payload, *, catalog=None):
    """Replay provenance locally, without re-opening another Chat or trusting its state."""
    record = payload['reference_copy']
    if type(record) is dict and record.get('schema')=='aurora.chat-project-copy.v1':
        from aurora_chat_project_copy import validate_project_copy
        return validate_project_copy(catalog,scope,before,payload)
    if type(record) is dict and record.get('schema') != SCHEMA and catalog is not None:
        from aurora_chat_reviewer_handoff import SCHEMA as HANDOFF_SCHEMA, validate_record
        if record.get('schema') == HANDOFF_SCHEMA:
            return validate_record(catalog,scope,before,payload)
    if type(record) is not dict or set(record) != {
            'schema','plan','review_sha256','source_revision','changes'}:
        raise ValueError('Invalid context copy record.')
    plan = checked_copy_plan(record['plan'],scope['chat_id'])
    rows = record['changes']
    if (record['schema'] != SCHEMA or not is_digest(record['review_sha256'])
            or type(record['source_revision']) is not int or record['source_revision'] < 1
            or plan['target_version'] != payload['expected_version']
            or type(rows) is not list or len(rows) != len(plan['include'])):
        raise ValueError('Context copy lineage differs from the saved revision.')
    validate_changes(before,payload['config'],plan,rows)


def validate_changes(before, after, plan, rows):
    '''Rebuild only the selected references and prove all other fields survived.'''
    offered = [None]*8
    for index,row in zip(plan['include'],rows):
        if type(row) is not dict or type(row.get('target_index')) is not int:
            raise ValueError('Invalid reference mapping.')
        pos = row['target_index']
        if not 0 <= pos < len(after['references']):
            raise ValueError('Missing copied reference.')
        offered[index] = after['references'][pos]
    reconstructed,decisions = _merge(before,offered,plan)
    if (before == after or reconstructed != after or canonical(rows) != canonical(decisions)
            or any(r['action'] not in ('append','replace','already_present') for r in decisions)):
        raise ValueError('Saved reference mapping cannot change other material.')


def reference_lineage(event, index):
    """Report the immediate source on this saved version without fetching it."""
    record = event['payload'].get('reference_copy')
    if record and record['schema']=='aurora.chat-project-copy.v1':
        from aurora_chat_project_copy import project_lineage
        return project_lineage(record,index)
    if record and record['schema'] != SCHEMA:
        from aurora_chat_reviewer_handoff import SCHEMA as HANDOFF_SCHEMA, lineage
        if record['schema'] != HANDOFF_SCHEMA:
            raise ValueError('Unknown reference provenance.')
        return lineage(record, index)
    if record:
        plan = record['plan']
        for row in record['changes']:
            if index == row['target_index'] and row['action'] in ('append','replace'):
                return dict(copied_from=dict(chat_id=plan['source_chat_id'],
                    revision=record['source_revision'],reference=deepcopy(plan['source_reference']),
                    reference_index=row['source_index'],sha256=row['sha256'],action=row['action']))
    return {}


def _snapshot(catalog, chat_id, *, request=None):
    """Read without initializing an empty Chat or repairing an interrupted one."""
    from aurora_chat_history import existing_history_state, SCHEMA as HISTORY_SCHEMA
    scope,state=existing_history_state(catalog,chat_id)
    if state is None:
        header = dict(schema=HISTORY_SCHEMA,scope=scope,coverage='explicit_records_only')
        return context_view(scope),None,(1,len(canonical(header)))
    return (context_view(scope,state['context_latest']),state['context_requests'].get(request),
            (len(state['events']),state['bytes']))


def _saved(history, event, plan, review, *, schema=SCHEMA):
    record = event['payload'].get('reference_copy')
    if (not record or record['schema'] != schema or record['plan'] != plan
            or record['review_sha256'] != review):
        return dict(save_status='different_intent', receipt=None, reference=None)
    view = context_view(history.scope,event)
    return dict(save_status='confirmed',receipt=history._receipt(event,duplicate=True),
                reference=view['reference'],revision=view['revision'],
                source_revision=record['source_revision'],changes=deepcopy(record['changes']))


def _result(view):
    if len(canonical(view)) > MAX_RESULT_BYTES:
        raise ValueError('Context sharing response exceeds 32 KiB. No partial result.')
    return view


def share_references(catalog, chat_id, action, fields, *, owner, check, work_token):
    """Operator-only bridge. No watcher, model request, path resolution or automatic Send."""
    if action not in ACTIONS:
        raise ValueError('Unknown context sharing operation.')
    plan = (checked_copy_plan(fields['copy_plan'],chat_id)
            if action not in ('shared_references','read_shared_reference') else None)
    source_id = plan['source_chat_id'] if plan else fields['source_chat_id']
    if type(source_id) is not str or not ID.fullmatch(source_id) or source_id == chat_id:
        raise ValueError('Select a different source Chat.')
    commit = action == 'apply_context_copy'
    inspect = action == 'inspect_context_copy'
    request = _request_id(fields['request_id']) if plan else None
    if commit or inspect:
        review = fields['review_sha256']
        if not is_digest(review):
            raise ValueError('Exact preview digest required.')
    check()
    with catalog._lock:
        work_token.check()
        target,prior,usage = _snapshot(catalog,chat_id,request=request)
        work_token.check()
        scope = target['scope']
        common = dict(schema=SCHEMA,scope=scope,selected_for_send=False,
                      runtime_activation=False,queue_changed=False)
        if commit or inspect:
            common.update(request_id=request, review_sha256=review, plan=plan)
            if prior:
                observed = _saved(catalog.open_history(chat_id),prior,plan,review)
                if commit and observed['save_status'] != 'confirmed':
                    raise ValueError('Context request ID reused with different intent.')
                return _result(dict(common,**observed))
            if inspect:
                return dict(common,save_status='not_recorded',receipt=None,reference=None)
        if prior:
            raise ValueError('This context request ID is already recorded. Inspect it before another review.')
        source,_,_ = _snapshot(catalog,source_id)
        work_token.check()
        if action == 'shared_references':
            page = _metadata(source)
            local = target['config']['references']
            for row,ref in zip(page['members'],source['config']['references']):
                row['local_matches'] = [i for i,item in enumerate(local) if _label(item)==_label(ref)]
            return _result(dict(common,source=page,destination=_metadata(target),
                                source_instructions_included=False))
        if action == 'read_shared_reference':
            if fields['side'] not in ('source','destination'):
                raise ValueError('Choose source or destination text.')
            side = source if fields['side']=='source' else target
            if context_reference(fields['context_reference']) != side['reference']:
                raise ValueError('Reference changed. Refresh before inspecting it.')
            index,offset,limit = (fields[k] for k in ('reference_index','offset','limit'))
            refs = side['config']['references']
            if (any(type(x) is not int for x in (index,offset,limit)) or not 0 <= index < len(refs)
                    or not 0 <= offset <= len(refs[index]['text']) or not 1 <= limit <= 2048):
                raise ValueError('Use an exact reference and a bounded excerpt.')
            ref = refs[index]
            part = ref['text'][offset:offset+limit]
            end = offset+len(part)
            return _result(dict(common,side=fields['side'],member_scope=side['scope'],reference=side['reference'],
                                member=_member(index,ref,full=True),offset=offset,text=part,
                                next_offset=end if end < len(ref['text']) else None))
        preview,config,record = _preview(source,target,plan,owner,request,usage)
        if not commit:
            return _result(preview)
        if not preview['copy_available'] or review != preview['review_sha256']:
            raise ValueError('Resolve conflicts and review the exact copy before saving.')
        # Use the existing context publication, duplicate and capacity authority.
        work_token.check()
        history = catalog.open_history(chat_id)
        fresh = history._load()
        catalog._authorize_chat(chat_id,'context')
        work_token.check()
        saved = history._save_context_revision(fresh,normalize_context(config),
            expected_version=plan['target_version'],request_id=request,reference_copy=record)
        view = saved['context']
        return _result(dict(common,save_status='confirmed',receipt=saved['receipt'],
                            reference=view['reference'],revision=view['revision'],
                            source_revision=record['source_revision'],changes=record['changes']))
