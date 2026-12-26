"""Read-only presentation of bounded archive evidence, never a reconstructed state."""
import json
from datetime import datetime, timezone


def pretty(value):
    return json.dumps(value, ensure_ascii=False, indent=2)


def compact_utc_range(start, end):
    """Compact table labels only; exact source dates remain in the detail/evidence view."""
    try:
        dates = [datetime.fromisoformat(v.replace('Z', '+00:00')) for v in (start, end)]
        if any(v.tzinfo is None for v in dates):
            raise ValueError('Missing timezone')
        first, last = [v.astimezone(timezone.utc) for v in dates]
        left = first.strftime('%Y-%m-%d %H:%M:%S')
        right = last.strftime('%H:%M:%S' if first.date() == last.date() else '%Y-%m-%d %H:%M:%S')
        return left + ' → ' + right
    except (ValueError, TypeError, AttributeError):
        return str(start or 'unknown') + ' → ' + str(end or 'unknown')


def message_text(row):
    if not isinstance(row, dict):
        return pretty(row)
    lines = [f"Message {row.get('message_id', 'unknown')} · {row.get('role', 'unknown')}",
             f"Sent: {row.get('timestamp_iso') or row.get('timestamp') or 'unknown'} · Model: {row.get('model') or 'unknown'} ({row.get('model_source') or 'unknown'})"]
    if row.get('edited_by') or row.get('edited_at'):
        lines.append(f"Edited by: {row.get('edited_by') or 'unknown'} · Edited: {row.get('edited_at') or 'unknown'}")
    labels={key:row[key] for key in ('Exemption','pinned','important','pin_state_explicit',
            'importance','relevance','sticky','decay_minutes','token_count') if key in row}
    if labels:
        lines.append('Historical labels (not current protection or inclusion): '+pretty(labels))
    if 'context_policy' in row:
        lines.append('Saved policy at this revision; effective runtime mode is not established here: '+pretty(row['context_policy']))
    details={key:row[key] for key in ('policy_modified_by','policy_modified_at',
            'description','comment','tags','keywords') if key in row}
    if details:
        lines.append('Recorded annotations / policy attribution: '+pretty(details))
    if row.get('body_stored') is False:
        lines.append('[Body not recorded in metadata mode; original text is unavailable here.]')
    elif 'content' in row:
        lines.append(row['content'] if isinstance(row['content'], str) else pretty(row['content']))
    else:
        lines.append('[No message body recorded in this entry.]')
    return '\n'.join(lines)


def mutation_evidence(intent, events):
    """Typed exact-ticket evidence shared by historical display and metadata search."""
    payload = intent['payload']
    outcomes = [e for e in events if e.get('kind') in ('mutation_applied', 'mutation_aborted')
                and e.get('operation_id') == intent.get('operation_id')]
    if not outcomes:
        return dict(status='unknown', text='Outcome not in this page; application is unknown here.', event=None)
    if len(outcomes) != 1:
        return dict(status='unknown', text='Conflicting or repeated outcome evidence; inspect Raw JSON.', event=None)
    event = outcomes[0]; ticket = event.get('payload', {})
    if not isinstance(ticket, dict):
        return dict(status='unknown', text='Malformed outcome evidence; inspect Raw JSON.', event=None)
    valid = (event.get('conversation_id') == intent.get('conversation_id')
             and event.get('seq', 0) > intent.get('seq', 0)
             and ticket.get('intent_event_id') == intent.get('event_id')
             and bool(intent.get('operation_id'))
             and ticket.get('operation_id') == intent['operation_id']
             and all(ticket.get(k) == payload.get(k) and bool(payload.get(k)) for k in ('before_hash', 'after_hash'))
             and ticket.get('applied') is (event['kind'] == 'mutation_applied'))
    if not valid:
        return dict(status='unknown', text='Outcome does not match this intent; application is unknown here. Inspect Raw JSON.', event=None)
    status = 'applied' if ticket['applied'] else 'aborted'
    return dict(status=status, text=f"Recorded {status} at event {event['seq']} ({event.get('recorded_at', 'unknown')}).",
                event={key:event[key] for key in ('event_id','event_hash','seq','recorded_at')})


def mutation_outcome(intent, events):
    """Keep the existing readable wording; no reads outside this page."""
    return mutation_evidence(intent, events)['text']


def event_text(event, events):
    payload = event.get('payload', {}); kind = event.get('kind', 'unknown')
    if not isinstance(payload, dict):
        payload = {'unrecognized_payload': payload}
    lines = [f"EVENT {event.get('seq', '?')} · {kind}",
             f"Recorded: {event.get('recorded_at', 'unknown')} · Actor: {payload.get('actor') or 'unknown'}",
             f"Event ID: {event.get('event_id', 'unknown')} · Operation ID: {event.get('operation_id') or 'none recorded'}"]
    # Unknown schema stays visible as evidence rather than being guessed or raising in Tk.
    if (kind == 'baseline' and not isinstance(payload.get('entries'), list)
        or kind == 'mutation_intent' and not all(isinstance(payload.get(k), list) for k in ('added','removed','edited'))
        or kind == 'mutation_intent' and any(not isinstance(e, dict) for e in payload.get('edited', []))):
        lines.append('Unrecognized payload structure; displaying recorded fields.\n' + pretty(payload))
    elif kind == 'baseline':
        lines.extend(['Observed baseline, not proof of original send order or earlier text.',
                      'Reason: ' + str(payload.get('reason', 'unknown')), str(payload.get('coverage', 'Partial coverage'))])
        lines.extend(message_text(row) for row in payload.get('entries', []))
    elif kind == 'mutation_intent':
        lines.extend(['Operation: ' + str(payload.get('operation', 'unknown')), mutation_outcome(event, events)])
        for key, label in (('added', 'Addition candidate'), ('removed', 'Removal candidate — prior recorded text')):
            for row in payload.get(key, []):
                lines.extend([label, message_text(row)])
        for edit in payload.get('edited', []):
            lines.extend(['Revision candidate — before', message_text(edit.get('before', {})),
                          'Revision candidate — after', message_text(edit.get('after', {}))])
        if payload.get('before_order') != payload.get('after_order'):
            lines.extend(['Order before: ' + pretty(payload.get('before_order')), 'Order after: ' + pretty(payload.get('after_order'))])
    elif kind in ('mutation_applied', 'mutation_aborted'):
        lines.extend(['Recorded outcome: ' + kind.removeprefix('mutation_'),
                      'Intent event: ' + str(payload.get('intent_event_id', 'unknown')),
                      'The intent and its text may be on another page; no missing content is inferred.'])
    elif kind == 'append_suppressed':
        lines.extend(['Not admitted to active context. Reason: ' + str(payload.get('reason', 'unknown')),
                      message_text(payload.get('entry', {}))])
    else:
        lines.append(pretty(payload))
    return '\n'.join(lines[:3]) + '\n\n' + '\n\n'.join(lines[3:])


def readable_result(result):
    """Format an already-loaded result; no files, links, images or providers are accessed."""
    if not result:
        return 'No event page loaded.'
    if result.get('schema') in ('aurora_historical_search_view_v1','aurora_historical_message_evidence_v1'):
        from aurora_historical_search_views import readable_search, readable_evidence
        try:return readable_search(result) if result['schema']=='aurora_historical_search_view_v1' else readable_evidence(result)
        except (ValueError,KeyError,TypeError,IndexError):
            return 'Historical search/evidence format is incomplete or unsupported. Inspect Raw JSON; nothing was read or changed.\n'+pretty(result)
    if 'handle' in result and 'events' not in result:
        return ('METADATA ONLY — no event bodies loaded.\n\n' + str(result.get('title', 'Untitled segment'))
                + '\nRecorded from: ' + str(result.get('time_start', 'unknown'))
                + '\nRecorded through: ' + str(result.get('time_end', 'unknown'))
                + '\nCoverage: ' + str(result.get('coverage', 'unknown'))
                + '\n\nFile presence is not integrity verification.\n\n' + pretty(result))
    payload = result.get('payload') or result.get('record', {}).get('payload') or result
    events = payload.get('events')
    if not isinstance(events, list):
        return pretty(result)
    status = result.get('status', 'unknown')
    header = [f'HISTORICAL EVENT VIEW · {len(events)} events · result: {status}',
              'Partial recording coverage. This is event evidence, not a restored conversation or current state.',
              'Baseline text may already have been edited. Outcomes are paired only within this displayed range.',
              'Raw JSON retains all fields, hashes and exact source provenance. No external content is opened.']
    if result.get('source_revalidated') is False:
        header.append('Saved reference verified; current source availability/freshness was not revalidated.')
    if result.get('scope'):
        header.append(result['scope'])
    return '\n'.join(header) + '\n\n' + '\n\n' + ('\n\n' + '─' * 48 + '\n\n').join(event_text(e, events) for e in events)
