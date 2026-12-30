"""Operator discovery and review of project shelves. Reading never opens a queue."""
from copy import deepcopy
import sqlite3

from aurora_chat_catalog import CLIENT_ID, ChatCatalogBlocked, _request_id
from aurora_chat_context import context_reference
from aurora_chat_context_sharing import _label, _member, _metadata, _result, _snapshot
from aurora_chat_project_shelves import (MAX_ITEMS, MAX_PAGE, MAX_WRITES, NOTICE, SCHEMA,
    capacity, checked_plan, curator, new_id, prior_save, publish, require_chat, version)
from aurora_chat_settings import digest
from aurora_input_recovery import is_digest
from aurora_runtime_work import WorkCancelled


LISTS = ('project_chats','project_shelves')
PUBLICATION = ('preview_project_shelf','save_project_shelf','inspect_project_shelf_save')
COPIES = ('preview_project_copy','apply_project_copy','inspect_project_copy')
READS = (*LISTS,'project_sources','read_project_source','project_shelf','read_project_reference',
         PUBLICATION[0],PUBLICATION[2],COPIES[0],COPIES[2])
ACTIONS = (*READS,'save_project_shelf','apply_project_copy')


def _summary(shelf_id, state, chat):
    """Do not disclose pending, withdrawn or unrelated shelves to other Chats."""
    owner = curator(shelf_id)
    current = state['last']
    plan = current['plan'] if current else None
    if chat!=owner and (state['pending'] or not plan or plan['withdraw'] or chat not in plan['members']):
        return None
    eligible = [i for i in plan['items'] if chat not in i['exclude']] if plan else []
    return dict(shelf_id=shelf_id,curator_id=owner,is_curator=chat==owner,
                name=plan['name'] if plan else 'Unconfirmed shelf',
                revision=current['revision'] if current else 0,
                version=current['version'] if current else None,
                pending_request=state['pending'],visible_count=len(eligible) if not state['pending'] else 0,
                status='pending' if state['pending'] else 'withdrawn' if plan['withdraw'] else 'active')


def _page(catalog, common, action, fields, controller):
    chat = common['scope']['chat_id']
    if action=='project_chats':
        rows = [dict(chat_id=key,title=row['metadata']['title']) for key,row in catalog._rows.items()
                if row['status']=='created' and key not in catalog._managed]
    else:
        rows = [row for key,state in catalog._projects.items() if (row:=_summary(key,state,chat))]
    offset,limit,expected = (fields[k] for k in ('offset','limit','version'))
    current = digest([SCHEMA,action,controller,common['scope'],rows])
    if (type(offset) is not int or not 0<=offset<=len(rows) or type(limit) is not int or not 1<=limit<=MAX_PAGE
            or (expected!=current and (offset or expected is not None))):
        raise ValueError('The project list changed. Refresh from the first page.')
    end = min(offset+limit,len(rows))
    return _result(dict(common,version=current,offset=offset,total=len(rows),entries=deepcopy(rows[offset:end]),
                        next_offset=end if end<len(rows) else None))


def _excerpt(common, fields, view, index, *, side, **extra):
    if not view or view['reference']!=context_reference(fields['context_reference']):
        raise ValueError('Saved source changed. Review the current publication.')
    refs = view['config']['references']
    offset,limit = fields['offset'],fields['limit']
    if (type(index) is not int or not 0<=index<len(refs) or type(offset) is not int or
            not 0<=offset<=len(refs[index]['text']) or type(limit) is not int or not 1<=limit<=2048):
        raise ValueError('Choose an available reference and a bounded text range.')
    ref = refs[index]
    part = ref['text'][offset:offset+limit]
    end = offset+len(part)
    return _result(dict(common,member_scope=view['scope'],reference=view['reference'],side=side,
                        member=_member(index,ref,full=True),text=part,offset=offset,
                        next_offset=end if end<len(ref['text']) else None,**extra))


def selected(catalog, chat, shelf_id, expected):
    """Check current audience before a source is opened, even on direct reads."""
    curator(shelf_id)
    state = catalog._projects.get(shelf_id)
    row = _summary(shelf_id,state,chat) if state else None
    if not row or row['status']=='pending' or not is_digest(expected) or row['version']!=expected:
        raise ValueError('This shelf is unavailable or has changed. Refresh the project list.')
    return row,state['last']['plan']


def _resolve(catalog, item, sources, token):
    """Never follow an index into a newer context or substitute old text on failure."""
    chat = item['source_chat_id']
    if chat not in sources:
        token.check()
        require_chat(catalog,chat)
        try:
            sources[chat] = _snapshot(catalog,chat)[0]
        except WorkCancelled:
            raise
        except (ChatCatalogBlocked,OSError,ValueError,sqlite3.Error):
            if catalog._faulted:
                raise
            sources[chat] = None
        token.check()
    view = sources[chat]
    if not view or not view['reference']:
        return 'source_unavailable',None
    if view['reference']!=item['source_reference']:
        return 'source_changed',None
    if item['reference_index']>=len(view['config']['references']):
        return 'source_unavailable',None
    return 'available',view


def resolve_items(catalog, plan, chat, token, *, destination=None, include=None):
    """Resolve the visible subset. Excluded items do not trigger even a source lookup."""
    sources = {chat:destination} if destination else {}
    rows,offered,origins = [],[None]*len(plan['items']),{}
    for pos,item in enumerate(plan['items']):
        if chat in item['exclude'] or (include is not None and pos not in include):
            continue
        status,view = _resolve(catalog,item,sources,token)
        row = dict(index=pos,priority=item['priority'],status=status,
                   source_chat_id=item['source_chat_id'],reference_index=item['reference_index'],
                   source_reference=deepcopy(item['source_reference']))
        if view:
            index = item['reference_index']
            offered[pos] = ref = view['config']['references'][index]
            row.update(member=_member(index,ref),source_revision=view['revision'])
            origins[pos] = dict(source_chat_id=item['source_chat_id'],source_revision=view['revision'],
                                source_reference=deepcopy(item['source_reference']),reference_index=index)
            if destination:
                row['local_matches'] = [i for i,x in enumerate(destination['config']['references'])
                                        if _label(x)==_label(ref)]
        rows.append(row)
    rows.sort(key=lambda x:-x['priority'])
    return rows,offered,origins


def _details(catalog, common, fields, token):
    chat = common['scope']['chat_id']
    summary,plan = selected(catalog,chat,fields['shelf_id'],fields['version'])
    try:
        target = _snapshot(catalog,chat)[0]
    except WorkCancelled:
        raise
    except (ChatCatalogBlocked,OSError,ValueError,sqlite3.Error):
        if catalog._faulted or not summary['is_curator']:
            raise
        # The curator must still be able to withdraw a damaged source.
        target = None
    token.check()
    items,_,_ = resolve_items(catalog,plan,chat,token,destination=target)
    # Resolve visible titles from this verified catalog. Never expose the names
    # of other members or excluded sources to a recipient.
    actors = [summary['curator_id'],chat]
    actors.extend(plan['members'] if summary['is_curator'] else [i['source_chat_id'] for i in items])
    titles = {k:require_chat(catalog,k)['metadata']['title'][:48] for k in actors}
    return _result(dict(common,shelf=summary,items=items,titles=titles,
        excluded_count=len(plan['items'])-len(items),destination=_metadata(target) if target else None,
        plan=deepcopy(plan) if summary['is_curator'] else None))


def _read(catalog, common, fields, token):
    chat = common['scope']['chat_id']
    summary,plan = selected(catalog,chat,fields['shelf_id'],fields['version'])
    pos,side = fields['reference_index'],fields['side']
    if summary['status']!='active' or type(pos) is not int or not 0<=pos<MAX_ITEMS:
        raise ValueError('Choose an available project reference.')
    if side=='source':
        if pos>=len(plan['items']) or chat in plan['items'][pos]['exclude']:
            raise ValueError('This item is unavailable to the current Chat.')
        item = plan['items'][pos]
        _,view = _resolve(catalog,item,{},token)
        index = item['reference_index']
    elif side=='destination':
        view = _snapshot(catalog,chat)[0]
        index = pos
    else:
        raise ValueError('Choose source or destination.')
    return _excerpt(common,fields,view,index,side=side,shelf_id=summary['shelf_id'],
                    version=summary['version'],reference_index=pos)


def _review(catalog, common, plan, request, controller, token):
    scope = common['scope']
    chat = scope['chat_id']
    key = plan['shelf_id'] or new_id(scope,request)
    state = catalog._projects.get(key)
    if state:
        _,previous = selected(catalog,chat,key,plan['expected_version'])
        last = state['last']
    elif plan['shelf_id']:
        raise ValueError('This shelf is unavailable. Refresh before revising.')
    else:
        last = previous = None
    for member in plan['members']:
        require_chat(catalog,member)
    items,_,_ = resolve_items(catalog,plan,chat,token)
    issues = []
    # Revocation must remain possible while earlier sources are stale or gone.
    # Retained stale pointers remain unreadable. New pointers must resolve exactly.
    old = (previous or {}).get('items',[])
    for row in items:
        item = plan['items'][row['index']]
        if row['status']!='available' and not any(
                all(item[k]==x[k] for k in ('source_chat_id','source_reference','reference_index'))
                for x in old):
            issues.append(row['status'])
    if previous and ((plan['withdraw'] and previous['withdraw']) or
                     all(plan[k]==previous[k] for k in ('name','members','items','withdraw'))):
        issues.append('unchanged')
    room = capacity(catalog,plan)
    if room:
        issues.append(room)
    revision = last['revision']+1 if last else 1
    before = (previous or {}).get('members',[])
    view = dict(common,shelf_id=key,request_id=request,plan=deepcopy(plan),revision=revision,
                before=deepcopy(previous),version=version(scope,key,revision,plan),
                members_added=[x for x in plan['members'] if x not in before],
                members_removed=[x for x in before if x not in plan['members']],
                items=items,issues=issues,save_available=not issues,compatibility_notice=NOTICE,
                writes_remaining=max(0,MAX_WRITES-catalog._project_publications),
                withdrawal_separate=True)
    view['review_sha256'] = digest([SCHEMA,controller,view])
    return _result(view)


def _publish(catalog, common, action, fields, controller, token):
    scope = common['scope']
    plan = checked_plan(fields['shelf_plan'],scope['chat_id'])
    request = _request_id(fields['request_id'])
    if action=='preview_project_shelf':
        if catalog._journal.inspect_entry(client_id=CLIENT_ID,request_id=request):
            raise ValueError('Catalog request already recorded. Inspect the original publication.')
        return _review(catalog,common,plan,request,controller,token)
    review = fields['review_sha256']
    if not is_digest(review):
        raise ValueError('Supply the exact project review digest.')
    status,receipt = prior_save(catalog,scope,request,plan,review)
    duplicate = status=='confirmed'
    if action=='save_project_shelf' and not duplicate:
        if status!='not_admitted':
            raise ValueError('Unresolved or conflicting catalog request. Inspect before publishing.')
        preview = _review(catalog,common,plan,request,controller,token)
        if not preview['save_available'] or preview['review_sha256']!=review:
            raise ValueError('Publication changed. Review the exact members, exclusions and saved sources.')
        receipt = publish(catalog,scope,preview,token)
        status = 'confirmed'
    return _result(dict(common,request_id=request,review_sha256=review,save_status=status,
                        receipt=receipt,duplicate=duplicate,read_only=action=='inspect_project_shelf_save'))


def project_request(catalog, chat, action, fields, *, controller, check, token):
    """One explicit operator request. No path interpretation, automatic refresh or wake."""
    if action not in ACTIONS:
        raise ValueError('Unsupported project shelf command.')
    check()
    with catalog._lock:
        token.check()
        catalog.require_ordinary(chat)
        scope = dict(catalog_id=require_chat(catalog,chat)['catalog_id'],chat_id=chat)
        common = dict(schema=SCHEMA,scope=scope,runtime_activation=False,queue_changed=False,
                      selected_for_send=False,external_files_read=False,source_instructions_included=False)
        token.check()
        if action in LISTS:
            result = _page(catalog,common,action,fields,controller)
        elif action in PUBLICATION:
            result = _publish(catalog,common,action,fields,controller,token)
        elif action in COPIES:
            from aurora_chat_project_copy import project_copy
            result = project_copy(catalog,scope,action,fields,controller,token)
        elif action=='project_shelf':
            result = _details(catalog,common,fields,token)
        elif action=='read_project_reference':
            result = _read(catalog,common,fields,token)
        else:
            # Like direct Chat-to-Chat sharing, curation is an operator selection
            # of an ordinary source. An agent has no such implicit privilege.
            source = fields['source_chat_id']
            require_chat(catalog,source)
            view = _snapshot(catalog,source)[0]
            if action=='project_sources':
                result = _result(dict(common,source=_metadata(view)))
            else:
                result = _excerpt(common,fields,view,fields['reference_index'],side='source')
        token.check()
        return result
