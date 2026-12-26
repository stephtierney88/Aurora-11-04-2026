"""Frozen metadata explanations for request selection; never selects or mutates context."""
from collections import Counter
import copy

from aurora_context_accounting import identifier
from aurora_message_policy import policy_values, protected_for, PROTECTIONS

MAX_DETAILS = 128


def history_selection(state, before_marks, after_marks, after_init, sources):
    """Observe actual stage outputs, using the same detached history/policy snapshot."""
    config=state['selection_config'];mode=config['message_policy']
    def identities(rows):return {row.get('message_id') for row in rows if row.get('message_id')}
    selected=identities(before_marks);marked=identities(after_marks);deduped=identities(after_init)
    emitted=Counter(row.get('message_id') for row in sources if row.get('message_id') and row.get('component') in {'history','history_prefix'})
    counts=Counter();rows=[];missing=0
    for index,entry in enumerate(state['history_store']):
        identity=identifier(entry.get('message_id'));values=policy_values(entry,mode)
        content=entry.get('content',{});kind=content.get('type','unknown') if isinstance(content,dict) else 'unknown'
        if not identity:reason='identity_unknown';missing+=1
        elif identity not in selected:
            reason=('message_policy_exclude' if values['inclusion']=='exclude' else
                    'outside_'+kind+'_recency_window' if kind in {'text','image'} else 'unsupported_history_type')
        elif identity not in marked:reason='context_mark_omission'
        elif identity not in deduped:reason='exact_init_copy_already_in_system'
        elif not emitted[identity]:reason='not_emitted_by_history_packer'
        else:reason='explicit_always' if values['inclusion']=='always' else 'recent_'+kind+'_window'
        counts[reason]+=1
        row=dict(message_id=identity,retained=True,kind=kind,policy_mode=mode,inclusion=values['inclusion'],
                 placement=values['placement'],exemption=identifier(entry.get('Exemption','')),
                 protection={name:protected_for(entry,name,mode) for name in PROTECTIONS},
                 selected_after_policy=identity in selected,selected_after_marks=identity in marked,
                 selected_after_init=identity in deduped,assembled_occurrences=emitted[identity] if identity else 0,
                 reason=reason,retained_index=index)
        # Prioritize assembled/explicitly omitted/protected rows; bound detail storage.
        priority=(0 if emitted[identity] else 1 if reason in {'message_policy_exclude','context_mark_omission','exact_init_copy_already_in_system'}
                  else 2 if any(row['protection'].values()) else 3)
        rows.append((priority,index,row))
        if len(rows)>MAX_DETAILS*2:rows=sorted(rows,key=lambda item:item[:2])[:MAX_DETAILS]
    detailed=sorted(sorted(rows,key=lambda item:item[:2])[:MAX_DETAILS],key=lambda item:item[1])
    return dict(captured_at_epoch=state['selection_captured_at_epoch'],config=copy.deepcopy(config),
                retained_count=len(state['history_store']),reason_counts=dict(counts),identity_unknown_count=missing,
                selected_after_policy=len(before_marks),selected_after_marks=len(after_marks),selected_after_init=len(after_init),
                rows=[row for _,_,row in detailed],rows_omitted=len(state['history_store'])-len(detailed),
                scope='Retained history at selection, not deleted/decayed/archive history. Protection does not guarantee inclusion.')


def attachment_selection(state):
    """Catalogue metadata only; called inside the attachment loader's own lock."""
    counts=Counter();rows=[]
    for item in state['records']:
        destination=state['bindings'].get(item['id'],'reference')
        selected=destination in {'system','pinned','handoff'}
        reason='explicit_'+destination+'_attachment' if selected else 'reference_only' if destination=='reference' else 'destination_not_in_attachment_stage'
        counts[reason]+=1
        row=dict(source_id=identifier(item['id']),source_digest=item['digest'],destination=identifier(destination),
                 selected_as_attachment=selected,reason=reason)
        if item['id'] in state.get('attachment_views',{}):row['attachment_view']=copy.deepcopy(state['attachment_views'][item['id']])
        rows.append((not selected,row))
        if len(rows)>MAX_DETAILS*2:rows=sorted(rows,key=lambda item:item[0])[:MAX_DETAILS]
    rows=sorted(rows,key=lambda item:item[0])[:MAX_DETAILS]
    return dict(record_count=len(state['records']),reason_counts=dict(counts),rows=[row for _,row in rows],
                rows_omitted=len(state['records'])-len(rows),
                scope='System/Pinned/Handoff attachment stage only. Init recipes/startup loading and reference traversal are separate; reference-only here is not a claim of absence elsewhere.')


def generated_selection(sources, decisions):
    """Observe component membership and captured generator gates, without bodies."""
    from aurora_context_accounting import fingerprint, natural
    rows=[]
    components=('task_objective','working_memory','retrieval','prompt_inclusion','command_readbacks','navigation_card')
    if 'horizon_context' in decisions: components += ('horizon_context',)
    for component in components:
        decision=decisions.get(component,{})
        members=[row for row in sources if row.get('component')==component]
        row=dict(component=component,assembled_occurrences=len(members),
            reason='included' if members else identifier(decision.get('reason')) or 'unknown_generator_reason',
            source_manifest_digest=fingerprint(members),
            generator_reason=identifier(decision.get('reason')) or 'unknown_generator_reason')
        for key in ('enabled','recovered'):
            if type(decision.get(key)) is bool:row[key]=decision[key]
        for key in ('records','remaining_pending','evicted_pending_total','cooldown_remaining_turns'):
            if natural(decision.get(key)) is not None:row[key]=decision[key]
        rows.append(row)
    return dict(rows=rows,scope='Captured generator gates and actual assembled components. No model-visible body, error text, query or tool result is copied here; no claim of provider use.')


def annotate_wire(selection, wire, *, failed=False):
    """Add observed evidence to a snapshot copy; never infer provider use/acceptance."""
    result=copy.deepcopy(selection)
    for group,key in (('history','message_id'),('attachments','source_id'),('generated','component')):
        for row in result.get(group,{}).get('rows',[]):
            identity=row.get(key)
            matches=[item for item in (wire or {}).get('rows',[]) if identity and item.get(key)==identity]
            if failed:status='unknown_wire_accounting_failed'
            elif wire is None:status='wire_not_observed'
            elif matches:status='observed_in_wire_payload'
            elif wire.get('rows_omitted'):status='unknown_wire_detail_limit'
            elif any(item.get('component')=='ambiguous_source' for item in wire.get('rows',[])):status='unknown_ambiguous_mapping'
            elif wire.get('inherited_context_unknown'):status='not_in_wire_delta_inherited_unknown'
            else:status='not_observed_in_wire_payload'
            row['wire_status']=status
            row['wire_occurrences_observed']=len(matches) if not failed and wire is not None else None
            row['wire_components_observed']=sorted({item['component'] for item in matches}) if not failed else []
    result['wire_scope']='Observed transport payload only; not proof of provider acceptance, attention or use. Transformed/unattributed content and inherited state may have unknown identity.'
    return result


def format_selection(selection):
    lines=['CONTEXT SELECTION — frozen request evidence']
    if selection.get('error'):
        return '\n'.join(lines+['Selection evidence unavailable ('+identifier(selection['error'])+'); request accounting remains separate.'])
    for group,identity in (('history','message_id'),('attachments','source_id')):
        data=selection.get(group)
        if not data:continue
        if data.get('error'):
            lines.append(group.title()+': evidence unavailable ('+identifier(data['error'])+')');continue
        lines.append(group.title()+': '+data['scope'])
        lines.append('Reasons: '+', '.join(f'{key}={value}' for key,value in data['reason_counts'].items()))
        for row in data['rows']:
            detail=f"  {row.get(identity) or '[identity unknown]'}: {row['reason']} · {row.get('wire_status','wire_not_observed')}"
            if row.get('wire_components_observed'):detail+=' via '+','.join(row['wire_components_observed'])
            if group=='history':
                protected=','.join(name for name,value in row['protection'].items() if value) or 'none'
                detail+=f" · protected against {protected} · placement {row['placement']}"
            lines.append(detail)
        if data['rows_omitted']:lines.append(f"  {data['rows_omitted']} rows omitted from detail; aggregate reasons cover all rows.")
    generated=selection.get('generated') or {}
    if generated:
        lines.append('Generated context: '+generated.get('scope',''))
        for row in generated.get('rows',[]):
            lines.append(f"  {row['component']}: {row['reason']} (generator: {row['generator_reason']}) · {row.get('wire_status','wire_not_observed')} · assembled={row['assembled_occurrences']}")
    return '\n'.join(lines)
