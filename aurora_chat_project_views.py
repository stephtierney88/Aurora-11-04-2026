"""Identity checks and readable summaries for the project shelf dialog."""
from copy import deepcopy

from aurora_chat_catalog import ID, CLIENT_ID, _title
from aurora_chat_context import context_reference
from aurora_chat_history import event_identity
from aurora_chat_project_shelves import (NOTICE, RECEIPT, SCHEMA, checked_plan, curator,
                                         new_id, version)
from aurora_chat_project_copy import SCHEMA as COPY
from aurora_chat_settings import digest
from aurora_control_plane import mutation_admission_id
from aurora_input_recovery import is_digest


def caption(value, limit=66):
    """Keep untrusted text on its own line. The exact full label remains in Read."""
    text=' '.join(''.join(c if c.isprintable() else ' ' for c in value).split())
    return text[:limit]+('…' if len(text)>limit else '') or '(no printable label)'


def checked_header(value, action, scope):
    schema=COPY if action in ('preview_project_copy','apply_project_copy','inspect_project_copy') else SCHEMA
    if (type(value) is not dict or value.get('schema')!=schema or value.get('scope')!=scope
            or any(value.get(k) is not False for k in
                   ('runtime_activation','queue_changed','selected_for_send','external_files_read'))):
        raise ValueError('Project receipt belongs to a different Chat or reports unexpected effects.')


def _check_summary(row,chat):
    owner=curator(row['shelf_id'])
    _title(row['name'])
    if (row['curator_id']!=owner or row['is_curator'] is not (owner==chat)
            or row['status'] not in ('active','pending','withdrawn')
            or (owner!=chat and row['status']!='active')
            or type(row['visible_count']) is not int or not 0<=row['visible_count']<=8
            or type(row['revision']) is not int or row['revision']<0
            or (row['status']!='pending' and (not row['revision'] or not is_digest(row['version'])))):
        raise ValueError('Project identity or membership changed.')


def checked_page(value, action, fields):
    rows,offset,total=value['entries'],value['offset'],value['total']
    if (type(rows) is not list or type(offset) is not int or type(total) is not int or not 0<=offset<=total<=128
            or offset!=fields['offset'] or len(rows)!=min(fields['limit'],total-offset)
            or not is_digest(value['version']) or fields['version'] not in (None,value['version'])
            or value['next_offset']!=(offset+len(rows) if offset+len(rows)<total else None)):
        raise ValueError('The project list changed. Refresh from the first page.')
    if action=='project_chats':
        for row in rows:
            _title(row['title'])
            if not ID.fullmatch(row['chat_id']):raise ValueError('Invalid member ID.')
    else:
        for row in rows:_check_summary(row,fields['chat_id'])
    return deepcopy(value)


def checked_metadata(page, scope):
    if (page['scope']!=scope or type(page['revision']) is not int or page['revision']<0
            or not is_digest(page['version']) or type(page['members']) is not list or len(page['members'])>8):
        raise ValueError('Expected saved reference metadata from the selected Chat.')
    if page['revision']:
        if context_reference(page['reference'])['version']!=page['version']:
            raise ValueError('Saved reference version changed.')
    elif page['reference'] is not None or page['members']:
        raise ValueError('Empty snapshot has unexpected references.')
    for i,row in enumerate(page['members']):
        if row['index']!=i or not is_digest(row['sha256']):
            raise ValueError('Unexpected reference slot or digest.')
    return deepcopy(page)


def checked_detail(value, fields):
    header,plan,items=value['shelf'],value['plan'],value['items']
    chat=fields['chat_id']
    _check_summary(header,chat)
    if (any(header[k]!=fields[k] for k in ('shelf_id','version')) or header['status']=='pending'
            or type(items) is not list or header['visible_count']!=len(items)
            or type(value['excluded_count']) is not int or not 0<=value['excluded_count']<=8-len(items)):
        raise ValueError('The shelf changed. Choose it again.')
    if value['destination'] is not None:checked_metadata(value['destination'],value['scope'])
    expected={header['curator_id'],chat}
    if header['is_curator']:
        checked_plan(plan,chat)
        expected.update(plan['members'])
        if (len(plan['items'])!=len(items) or plan['name']!=header['name'] or
                version(value['scope'],header['shelf_id'],header['revision'],plan)!=header['version']):
            raise ValueError('The curator received a different publication.')
    elif plan is not None or value['destination'] is None:
        raise ValueError('Unexpected project policy or destination.')
    seen=set()
    for row in items:
        i=row['index']
        if (type(i) is not int or not 0<=i<8 or i in seen or
                row['status'] not in ('available','source_changed','source_unavailable')
                or not ID.fullmatch(row['source_chat_id']) or type(row['priority']) is not int
                or not 0<=row['priority']<=9 or type(row['reference_index']) is not int
                or not 0<=row['reference_index']<8):
            raise ValueError('Invalid published item.')
        seen.add(i)
        expected.add(row['source_chat_id'])
        context_reference(row['source_reference'])
        if plan and any(row[k]!=plan['items'][i][k] for k in
                        ('source_chat_id','source_reference','reference_index','priority')):
            raise ValueError('Project pointer changed.')
        if row['status']=='available':
            if (row['member']['index']!=row['reference_index'] or not is_digest(row['member']['sha256'])
                    or any(type(j) is not int or not 0<=j<len(value['destination']['members'])
                           for j in row.get('local_matches',[]))):
                raise ValueError('Published reference or local match changed.')
        elif 'member' in row:
            raise ValueError('A stale pin cannot offer reference text.')
    if set(value['titles'])!=expected:
        raise ValueError('Unexpected project audience.')
    return deepcopy(value)


def checked_text(value, fields, expected):
    row=value['member']
    end=value['offset']+len(value['text'])
    if (value['member_scope']!=expected['scope'] or value['reference']!=fields['context_reference']
            or value['side']!=fields.get('side','source') or value['offset']!=fields['offset']
            or ('shelf_id' in fields and any(value[k]!=fields[k] for k in ('shelf_id','version','reference_index')))
            or any(row[k]!=expected['member'][k] for k in ('index','characters','sha256','utf8_bytes'))
            or not row['label'].startswith(expected['member']['label'])
            or end!=min(value['offset']+fields['limit'],row['characters'])
            or value['next_offset']!=(end if end<row['characters'] else None)):
        raise ValueError('Text excerpt does not match the selected reference.')


def checked_review(value, fields, detail, controller):
    if value['request_id']!=fields['request_id'] or not is_digest(value['review_sha256']):
        raise ValueError('The approval belongs to a different request.')
    if 'shelf_plan' in fields:
        plan=fields['shelf_plan']
        prev=detail['plan'] if detail and plan['shelf_id'] else None
        key=plan['shelf_id'] or new_id(value['scope'],fields['request_id'])
        rev=detail['shelf']['revision']+1 if prev else 1
        body={k:v for k,v in value.items() if k!='review_sha256'}
        if (plan!=value['plan'] or value['before']!=prev or value['shelf_id']!=key or
                value['compatibility_notice']!=NOTICE or value['revision']!=rev or
                version(value['scope'],key,rev,plan)!=value['version'] or
                digest([SCHEMA,controller,body])!=value['review_sha256'] or
                value['save_available'] is not (not value['issues'])):
            raise ValueError('Project approval does not match this draft and version.')
    else:
        source={r['index']:r for r in detail['items']}
        plan=fields['project_copy_plan']
        target=detail['destination']
        if (plan!=value['plan'] or value['source_revision']!=detail['shelf']['revision']
                or value['destination_revision']!=target['revision']
                or value['destination_reference']!=target['reference']
                or value['instructions_changed'] is not False or value['copy_available'] is not (not value['issues'])
                or [x['source_index'] for x in value['changes']]!=plan['include']
                or len(value['origins'])!=len(plan['include'])):
            raise ValueError('Copy approval differs from the displayed selections.')
        for row,origin in zip(value['changes'],value['origins']):
            item=source[row['source_index']]
            if (row['sha256']!=item['member']['sha256'] or
                    any(origin[k]!=item[k] for k in ('source_reference','source_revision','source_chat_id','reference_index'))):
                raise ValueError('The approved source changed.')


def checked_save(value, fields, attempt):
    if (not attempt or fields!=dict(attempt['fields'],chat_id=value['scope']['chat_id'])
            or any(value[k]!=fields[k] for k in ('request_id','review_sha256'))):
        raise ValueError('Project receipt does not match the original request.')
    scope,request,r=value['scope'],value['request_id'],value['receipt']
    copying='project_copy_plan' in fields
    if copying and value['plan']!=fields['project_copy_plan']:
        raise ValueError('Unexpected saved reference selection.')
    if value['save_status']!='confirmed':
        if r is not None:raise ValueError('Unconfirmed action supplied a receipt.')
        return
    if r['scope']!=scope or r['runtime_activation'] is not False:
        raise ValueError('Unexpected Chat scope or activation.')
    if copying:
        saved=context_reference(value['reference'])
        if (r['kind']!='chat_context_revision' or r['event_id']!=event_identity(scope,'context',request)
                or r['event_id']!=saved['event_id'] or r['event_hash']!=saved['event_hash']
                or r['context_version']!=saved['version'] or r['context_revision']!=value['revision']
                or value['revision']!=attempt['revision'] or value['changes']!=attempt['changes']):
            raise ValueError('Copy receipt does not identify the reviewed context revision.')
    else:
        plan=fields['shelf_plan']
        if (r['schema']!=RECEIPT or r['plan']!=plan or r['request_id']!=request
                or r['message_id']!=(plan['shelf_id'] or new_id(scope,request))
                or r['review_sha256']!=fields['review_sha256'] or r['terminal'] is not True
                or r['client_id']!=CLIENT_ID or r['mutation_admission_id']!=mutation_admission_id(CLIENT_ID,request)
                or r['command_digest']!=digest([SCHEMA,scope,request,plan,fields['review_sha256']])
                or r['status']!=('shelf_withdrawn' if plan['withdraw'] else 'shelf_saved')
                or r['replay_attempted'] is not False or r['version']!=attempt['version']
                or r['revision']!=attempt['revision']):
            raise ValueError('Publication receipt does not identify the reviewed shelf.')


def item_label(row):
    if row['status']=='source_changed':return 'Source changed · reselect the saved version'
    if row['status']=='source_unavailable':return 'Source unavailable · review or remove the pin'
    return caption(row['member']['label'])


def review_text(view, detail, name):
    if view['schema']==COPY:
        items={r['index']:r for r in detail['items']}
        result=['Only chosen references will be copied into this Chat.',
            'Instructions, unsaved drafts and queued messages stay unchanged.',
            'Select a saved snapshot separately before sending.',
            '',f"Local revision {view['destination_revision']}   ·   {view['reference_count_before']} → "
            f"{view['reference_count_after']} of 8 references",
            f"Saved size {view['saved_bytes_before']:,} → {view['saved_bytes_after']:,} of 16,384 bytes",
            f"History needs {view['history_bytes_required']:,} bytes. {view['history_bytes_available']:,} available.",'']
        labels={'replace':'Replace local','append':'Add','already_present':'Keep identical',
                'ambiguous_label':'Resolve duplicate labels','conflict':'Choose replacement or skip'}
        for row in view['changes']:
            item=items[row['source_index']]
            result.append(f"{labels[row['action']]}   ·   {item_label(item)}   ·   {name(item['source_chat_id'])}")
        result.append(f"\n{len(view['excluded'])} other shelf entries stay out.")
    else:
        plan=view['plan']
        result=[f"{caption(plan['name'],80)}   ·   revision {view['revision']}",NOTICE,'']
        if plan['withdraw']:
            result.append('Withdraw this whole shelf. Members lose future access to these references.')
        else:
            result.extend(['Selected Chats can inspect and copy eligible saved reference text.',
               'A publication never selects a prompt. Priority only sorts items.','',
               'Curator   '+name(view['scope']['chat_id']),
               'Members   '+(', '.join(map(name,plan['members'])) or 'Only the curator')])
            if view['members_added']:
                result.append('New members   '+', '.join(map(name,view['members_added'])))
                result.append('Each new member can read every item unless listed as excluded below.')
            for row in view['items']:
                item=plan['items'][row['index']]
                audience=', '.join(map(name,item['exclude'])) or 'None'
                current=[c for c in plan['members'] if c not in item['exclude']]
                old=view['before'] or {}
                prior=next((p for p in old.get('items',[]) if all(p[k]==item[k] for k in
                    ('source_chat_id','source_reference','reference_index'))),None)
                added=[c for c in current if not prior or c not in old.get('members',[]) or c in prior['exclude']]
                result.extend(['',f"Priority {item['priority']}   ·   {item_label(row)}",
                    f"From {name(item['source_chat_id'])}   ·   slot {item['reference_index']+1}   ·   "
                    f"saved version {item['source_reference']['version'][:12]}",
                    'Excluded   '+audience])
                if added:result.append('Gains access   '+', '.join(map(name,added)))
        if view['members_removed']:
            result.append('\nMembership removed   '+', '.join(map(name,view['members_removed'])))
        result.append(f"\n{view['writes_remaining']} publication revisions available before this change. Withdrawals are separate.")
    if view['issues']:
        help_text={'label_conflict':'Resolve local labels or allow one replacement.',
            'already_present':'All selected items are already here.', 'history_capacity':'No room in Chat history.',
            'reference_limit':'Only eight saved references fit. Choose fewer.', 'byte_limit':'The saved snapshot exceeds 16 KiB.',
            'publication_limit':'The publication limit is full. Withdrawal remains separate.',
            'journal_capacity':'The catalog journal has insufficient space.', 'unchanged':'There are no changes.',
            'source_changed':'Reselect changed sources.', 'source_unavailable':'Remove unavailable references.'}
        result=['Cannot save yet',*(help_text.get(k,k) for k in view['issues']),'',*result]
    return '\n'.join(result+['','Request   '+view['request_id']])
