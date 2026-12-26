"""Pure compaction selection: reading a protected row does not authorize deleting it."""
import copy
import re


TARGET_DEFAULTS = dict(profile='current_chat', include_history=True, include_protected=True,
    include_system_messages=True, include_previous_summaries=True, include_init=False,
    include_system_prompt=False, include_attached_sources=False, message_ids=[], source_ids=[],
    roles=[], last_messages=0, keep_recent=0, replace_protected=False, preview_only=False,
    expected_history_version='', max_input_chars=160000, summary_retention='keep_all',
    read_scope='selected', replace_message_ids=None)
TARGET_FIELDS = set(TARGET_DEFAULTS)


def normalize_targets(options):
    """Reject ambiguous/unsupported selectors before any provider or file operation."""
    values=copy.deepcopy(TARGET_DEFAULTS)
    values.update({key:value for key,value in options.items() if key in TARGET_FIELDS})
    if values['profile'] not in {'current_chat','legacy_history'}:
        raise ValueError('profile must be current_chat or legacy_history.')
    if values['read_scope'] not in ('selected','filtered_history'):
        raise ValueError('read_scope must be selected or filtered_history.')
    if not isinstance(values['summary_retention'],str) or values['summary_retention'] not in {'keep_all','supersede_selected_generated'}:
        raise ValueError('summary_retention must be keep_all or supersede_selected_generated.')
    if not values['include_history'] and values['summary_retention']!='keep_all':
        raise ValueError('Summary supersession requires history selection.')
    for key in ('include_history','include_protected','include_system_messages','include_previous_summaries',
                'include_init','include_system_prompt','include_attached_sources','replace_protected','preview_only'):
        if type(values[key]) is not bool:raise ValueError(key+' must be Boolean.')
    for key,ceiling in (('last_messages',2000),('keep_recent',2000),('max_input_chars',160000)):
        if type(values[key]) is not int or not 0<=values[key]<=ceiling:
            raise ValueError(key+f' must be an integer from 0 to {ceiling}.')
    if not values['max_input_chars']:raise ValueError('max_input_chars must be positive.')
    for key,ceiling in (('message_ids',2000),('source_ids',16),('replace_message_ids',2000)):
        ids=values[key]
        if key=='replace_message_ids' and ids is None:continue
        pattern='[0-9a-f]{32}' if key=='source_ids' else '[A-Za-z0-9:_-]{1,160}'
        if not isinstance(ids,list) or len(ids)>ceiling or any(not isinstance(i,str) or not re.fullmatch(pattern,i) for i in ids):
            raise ValueError(key+f' must contain at most {ceiling} exact source/message IDs.')
        if len(ids)!=len(set(ids)):raise ValueError(key+' contains duplicate IDs.')
    roles=values['roles']
    if not isinstance(roles,list) or len(roles)>6 or any(role not in ('user','assistant','system','developer','tool','function') for role in roles):
        raise ValueError('roles must list user, assistant, system, developer, tool or function.')
    if not isinstance(values['expected_history_version'],str) or (values['expected_history_version'] and not re.fullmatch('[0-9a-f]{64}',values['expected_history_version'])):
        raise ValueError('Use the exact history version from a selection preview.')
    if values['profile']=='legacy_history' and values['include_init']:
        raise ValueError('legacy_history already reads Init rows; use current_chat to opt into loaded Init separately.')
    if not values['include_history'] and any(values[key] for key in ('message_ids','roles','last_messages','keep_recent','replace_protected','expected_history_version')):
        raise ValueError('History selectors/replacement require include_history=true.')
    if not values['include_history'] and (values['read_scope']!='selected' or values['replace_message_ids'] is not None):
        raise ValueError('Read/replacement history scopes require include_history=true.')
    return values


def select_history(entries, options, *, policy_mode='legacy'):
    """Return exact selected and replaceable IDs. Init/generated memory remain protected."""
    from aurora_summary_context import protected
    from aurora_history_controls import history_exemption, history_version
    options=normalize_targets(options)
    version=history_version(entries)
    if options['expected_history_version'] and options['expected_history_version']!=version:
        raise ValueError('History differs from the requested version; preview the current selection.')
    ids=[row.get('message_id') for row in entries]
    if any(not isinstance(identity,str) or not re.fullmatch('[A-Za-z0-9:_-]{1,160}',identity) for identity in ids) or len(ids)!=len(set(ids)):
        raise ValueError('History needs unique stable message IDs before targeted compaction.')
    unknown=set(options['message_ids'])-set(ids)
    if unknown:raise ValueError('Selected message ID is missing; no partial selection.')
    candidates=[]
    if options['include_history']:
        for row in entries:
            exemption=history_exemption(row)
            if options['profile']=='current_chat' and exemption=='Init':continue
            if not options['include_protected'] and protected(row,policy_mode):continue
            if not options['include_system_messages'] and row.get('role') in {'system','developer'}:continue
            if not options['include_previous_summaries'] and row.get('summary_source_id'):continue
            if options['roles'] and row.get('role') not in options['roles']:continue
            if options['message_ids'] and row['message_id'] not in options['message_ids']:continue
            candidates.append(row)
    # Legacy reads only the final candidate set. Opt-in broad reads preserve the
    # pre-tail filtered set while applying keep_recent/last_messages to replacement.
    read_rows=candidates
    if options['keep_recent']:
        candidates=candidates[:-options['keep_recent']]
    if options['last_messages']:
        candidates=candidates[-options['last_messages']:]
    if options['read_scope']=='selected':read_rows=candidates
    if options['replace_message_ids'] is not None:
        outside=set(options['replace_message_ids'])-{row['message_id'] for row in candidates}
        if outside:raise ValueError('Replacement ID is missing or outside the replacement selection; no partial replacement.')
        candidates=[row for row in candidates if row['message_id'] in options['replace_message_ids']]
    selected=[row['message_id'] for row in read_rows]
    removable=[row['message_id'] for row in candidates if not protected(row,policy_mode) or
        (options['replace_protected'] and history_exemption(row) not in {'Init','PinnedInfo'})]
    return dict(options=options,history_version=version,selected_ids=selected,replaceable_ids=removable,
        replacement_candidate_ids=[row['message_id'] for row in candidates],
        selected_protected=sum(protected(row,policy_mode) for row in read_rows),rows=copy.deepcopy(read_rows))


def verify_supersession_candidate(row, store):
    """Only unchanged, explicitly identified compaction output may be superseded."""
    from aurora_summary_context import digest, compacted_history
    if row.get('summary_origin')!='aurora_compaction_v1':
        return None, 'unverified legacy/manual origin'
    if (row.get('Exemption')!='Handoff' or row.get('role')!='assistant' or row.get('pin_state_explicit')
            or row.get('pinned') or row.get('important') or row.get('edited_by') or row.get('edited_at')):
        return None, 'explicit protection or edit retained'
    try:
        record=store.read(row.get('summary_source_id',''))
        original=store.read(row.get('original_source_id',''))
        evidence=record.get('provenance',{})
        if (record.get('kind')!='summary' or evidence.get('operation')!='AURORA_COMPACTION'
                or record['original_id']!=original['id'] or original.get('kind')!='history'
                or original.get('provenance',{}).get('selection',{}).get('schema')!='aurora_compaction_selection_v1'):
            return None, 'unverified source lineage'
        expected=compacted_history([],record['text'],record['id'],original['id'],
                                   evidence.get('requested_model',''),evidence.get('provider_model',''))[0]
        if any(row.get(key)!=expected.get(key) for key in ('content','created_by','model','model_source')):
            return None, 'generated content or attribution changed'
        return dict(message_id=row['message_id'],source_id=record['id'],source_digest=record['digest'],
                    original_id=original['id'],original_digest=original['digest'],row_digest=digest(row)), ''
    except (OSError,ValueError,TypeError,KeyError):
        return None, 'original or summary archive unavailable/unverified'


def prepare_target(runtime, store, entries, options):
    """Freeze selected text plus optional immutable files; never follows reference links."""
    from aurora_summary_context import history_input, summary_input, digest
    policy_mode=getattr(runtime,'MESSAGE_POLICY_MODE','legacy')
    selected=select_history(entries,options,policy_mode=policy_mode)
    values=selected['options']
    supersession, skipped = [], []
    if values['summary_retention']=='supersede_selected_generated':
        for row in selected['rows']:
            if row['message_id'] not in selected['replacement_candidate_ids']:continue
            if not row.get('summary_source_id'):continue
            if policy_mode=='explicit' and row.get('context_policy'):
                skipped.append(dict(message_id=row['message_id'],reason='explicit message policy; not auto-superseded'));continue
            candidate,reason=verify_supersession_candidate(row,store)
            if candidate:supersession.append(candidate)
            else:skipped.append(dict(message_id=row['message_id'],reason=reason))
        removable=set(selected['replaceable_ids']) | {item['message_id'] for item in supersession}
        selected['replaceable_ids']=[identity for identity in selected['selected_ids'] if identity in removable]
    sections=[]
    if selected['rows']:sections.append('[Selected chat history]\n'+history_input(selected['rows']))
    separated=values['read_scope']!='selected' or values['replace_message_ids'] is not None
    if separated:
        sections.insert(0,'[Compaction scope]\nSummarize the replacement targets using the other selected rows as read-only supporting context. '
            'Do not present retained recent messages as removed. Replacement target message IDs: '+', '.join(selected['replaceable_ids']))
    extra=[]
    if values['include_init']:
        text=str(runtime.init_prompt)
        sections.append('[Loaded Init; read only, never replaced]\n'+text)
        extra.append(dict(kind='loaded_init',digest=digest(text),characters=len(text)))
    if values['include_system_prompt']:
        text=str(runtime.build_base_system_prompt(include_init_context=False))
        sections.append('[Current generated base system prompt; read only, never replaced]\n'+text)
        extra.append(dict(kind='base_system_prompt',digest=digest(text),characters=len(text)))
    identities=list(values['source_ids'])
    attachment_records={}
    if values['include_attached_sources']:
        attachment_records={record['id']:record for _,record in store.attachments()}
        identities.extend(attachment_records)
    identities=list(dict.fromkeys(identities))
    if len(identities)>16:raise ValueError('Select at most 16 source files per compaction.')
    for identity in identities:
        # Explicit source IDs deliberately request the original; attachment-only selection respects its view.
        record=store.read(identity) if identity in values['source_ids'] else attachment_records[identity]
        sections.append('[Explicit source '+identity+' · '+record['label']+']\n'+summary_input(record))
        extra.append(dict(kind='source',source_id=identity,digest=record['digest'],characters=len(record['text'])))
        if 'attachment_view' in record:
            extra[-1].update(attachment_view=record['attachment_view'],attachment_text_digest=record['attachment_text_digest'])
    text='\n\n'.join(sections)
    if not text.strip():raise ValueError('The selection has no input; broaden the filters or choose a source.')
    if len(text)>values['max_input_chars']:
        raise ValueError('Selection exceeds max_input_chars; narrow it. No text was truncated or replaced.')
    manifest=dict(schema='aurora_compaction_selection_v1',message_policy_mode=policy_mode,options=values,history_version=selected['history_version'],
        selected_ids=selected['selected_ids'],replaceable_ids=selected['replaceable_ids'],
        read_ids=selected['selected_ids'],replacement_candidate_ids=selected['replacement_candidate_ids'],
        read_only_ids=[identity for identity in selected['selected_ids'] if identity not in selected['replaceable_ids']],
        summary_after_message_id=(selected['replaceable_ids'][-1] if selected['replaceable_ids'] else '') if separated else (selected['selected_ids'][-1] if selected['selected_ids'] else ''),
        selected_protected=selected['selected_protected'],extra_sources=extra,input_chars=len(text),input_digest=digest(text),
        supersession_candidates=supersession,supersession_skipped=skipped,
        scope='Current retained chat at selection time, not historical logs or the exact last provider request. Image pixels and linked child sources are not loaded.')
    return text,manifest


def selection_readback(manifest):
    """Bound the continuously exported receipt while keeping the full selection in its archive."""
    options=copy.deepcopy(manifest['options'])
    options['message_ids']=options['message_ids'][:32]
    if options['replace_message_ids'] is not None:options['replace_message_ids']=options['replace_message_ids'][:32]
    return dict(schema=manifest['schema'],history_version=manifest['history_version'],options=options,
        option_message_ids_omitted=max(0,len(manifest['options']['message_ids'])-32),
        option_replace_ids_omitted=max(0,len(manifest['options']['replace_message_ids'] or [])-32),
        selected_count=len(manifest['selected_ids']),replaceable_count=len(manifest['replaceable_ids']),
        read_only_count=len(manifest.get('read_only_ids',[])),
        replaceable_ids_preview=manifest['replaceable_ids'][:32],replaceable_ids_omitted=max(0,len(manifest['replaceable_ids'])-32),
        read_only_ids_preview=manifest.get('read_only_ids',[])[:32],read_only_ids_omitted=max(0,len(manifest.get('read_only_ids',[]))-32),
        summary_after_message_id=manifest.get('summary_after_message_id',''),
        selected_protected=manifest['selected_protected'],extra_sources=manifest['extra_sources'],
        supersession_count=len(manifest.get('supersession_candidates',[])),
        supersession_preview=manifest.get('supersession_candidates',[])[:32],
        supersession_skipped_count=len(manifest.get('supersession_skipped',[])),
        supersession_skipped_preview=manifest.get('supersession_skipped',[])[:32],
        selected_ids_preview=manifest['selected_ids'][:32],selected_ids_omitted=max(0,len(manifest['selected_ids'])-32),
        input_chars=manifest['input_chars'],input_digest=manifest['input_digest'],scope=manifest['scope'])


def apply_target(entries, manifest, summary_row):
    """Replace only the frozen eligible subset; keep relative order of all other rows."""
    from aurora_history_controls import history_version
    if history_version(entries)!=manifest['history_version']:raise ValueError('History changed; candidate remains reference only.')
    selected=set(manifest['selected_ids']); removable=set(manifest['replaceable_ids'])
    if not removable:raise ValueError('Nothing replaceable; use candidate_only or explicit protected replacement.')
    if not removable<=selected:raise ValueError('Replacement must be a subset of the frozen read selection.')
    anchor=manifest.get('summary_after_message_id')
    if anchor is not None and anchor not in selected:raise ValueError('Summary insertion anchor is not in the read selection.')
    last=next(i for i,row in enumerate(entries) if row['message_id']==anchor) if anchor else max(i for i,row in enumerate(entries) if row['message_id'] in selected)
    result=[]
    for index,row in enumerate(entries):
        if row['message_id'] not in removable:result.append(copy.deepcopy(row))
        if index==last:result.append(copy.deepcopy(summary_row))
    return result
