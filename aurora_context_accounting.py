"""Request-local context accounting. Metadata only; never trims, retries or compacts."""
import copy
import hashlib
import json
import math
import re
import threading
import time
from collections import deque

SCHEMA = 'aurora_request_context_v1'
MAX_ROWS = 128
MAX_TEXT_CHARS = 1_000_000


def fingerprint(value):
    hasher = hashlib.sha256()
    for part in json.JSONEncoder(sort_keys=True, ensure_ascii=False, separators=(',', ':')).iterencode(value):
        hasher.update(part.encode('utf-8'))
    return hasher.hexdigest()


def identifier(value):
    return value if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,160}', value) and not value.startswith(('sk-', 'Bearer')) else ''


def natural(value):
    return value if type(value) is int and 0 <= value <= 10**12 else None


def normalize_limits(value):
    """Canonical per-model operator declarations; no wildcard capacities or guessed defaults."""
    if not isinstance(value, str) or len(value) > 12000:
        raise ValueError('Context limits must be a JSON object of at most 12,000 characters.')
    try:data = json.loads(value)
    except (ValueError, TypeError) as error:raise ValueError('Invalid context-limits JSON.') from error
    if not isinstance(data, dict) or len(data) > 32:raise ValueError('Use at most 32 exact model IDs.')
    for model, row in data.items():
        if not identifier(model) or not isinstance(row, dict) or set(row)-{'context_tokens', 'output_reserve'}:
            raise ValueError('Each exact model ID accepts context_tokens and optional output_reserve only.')
        capacity = row.get('context_tokens')
        reserve = row.get('output_reserve', 0)
        if type(capacity) is not int or not 1 <= capacity <= 10_000_000:
            raise ValueError('context_tokens must be a positive integer, at most 10,000,000.')
        if type(reserve) is not int or not 0 <= reserve < capacity:
            raise ValueError('output_reserve must be a nonnegative integer below context_tokens.')
    return json.dumps(data, sort_keys=True, separators=(',', ':'))


def content_key(message):
    """Match content across system→developer and text→input_text transport transformations."""
    content = message.get('content', '')
    parts = content if isinstance(content, list) else [content]
    normalized = []
    for part in parts:
        if isinstance(part, str):normalized.append(('text', part))
        elif isinstance(part, dict) and part.get('type') in {'text', 'input_text', 'output_text'}:
            normalized.append(('text', part.get('text', '')))
        elif isinstance(part, dict) and part.get('type') in {'image_url', 'input_image'}:
            image = part.get('image_url', '')
            normalized.append(('image', image.get('url', '') if isinstance(image, dict) else image))
        else:normalized.append(('other', part))
    return fingerprint(normalized)


def source_manifest(messages, labels):
    """Frozen order and source identities; no prompt text in the metadata manifest."""
    return [dict(position=i, content_digest=content_key(message), **labels.get(i, {'component':'unattributed'}))
            for i, message in enumerate(messages)]


def inspect_payload(payload, sources=()):
    """Count the actual submitted input, including instructions, tools and image/unknown parts."""
    model = identifier(payload.get('model'))
    encoding = None
    try:
        import tiktoken
        try:encoding = tiktoken.encoding_for_model(model)
        except KeyError:encoding = tiktoken.get_encoding('cl100k_base')
    except (ImportError, ValueError):pass
    method = (encoding.name + '; local estimate, framing approximate') if encoding else 'chars/4 estimate'
    used_chars = 0
    tokenization_complete = True
    def count(text):
        nonlocal used_chars, tokenization_complete
        if not isinstance(text, str):return 0
        if used_chars + len(text) > MAX_TEXT_CHARS:
            tokenization_complete = False
            return 0
        used_chars += len(text)
        try:return len(encoding.encode(text, disallowed_special=())) if encoding else math.ceil(len(text)/4)
        except Exception:
            tokenization_complete = False
            return 0
    buckets = {}
    for source in sources:buckets.setdefault(source['content_digest'], deque()).append(source)
    rows, totals = [], dict(text_tokens=0, framing_tokens=0, images=0, unknown_parts=0, messages=0)
    components = {}
    items = payload.get('messages', payload.get('input', []))
    if isinstance(items, str):items = [dict(role='user', content=items)]
    if not isinstance(items, list):items = [dict(type='unknown_input')]
    item_keys=[content_key(item) if isinstance(item,dict) and 'content' in item else fingerprint(item) for item in items]
    exact_order=len(items)==len(sources) and all(key==source['content_digest'] for key,source in zip(item_keys,sources))
    ambiguous={key for key,values in buckets.items() if len({(v.get('component'),v.get('message_id'),v.get('source_id')) for v in values})>1}
    extras = [('instructions', payload.get('instructions')), ('tools', payload.get('tools')),
              ('tool_choice', payload.get('tool_choice')), ('response_format', payload.get('response_format'))]
    text_format = payload.get('text')
    if isinstance(text_format, dict) and text_format.get('format'):
        extras.append(('response_format', text_format['format']))
    for position, item in enumerate(items):
        if not isinstance(item, dict):item = dict(type='unknown_input')
        digest = item_keys[position]
        origin = buckets.get(digest)
        source = sources[position] if exact_order else ({'component':'ambiguous_source'} if digest in ambiguous else origin.popleft() if origin else {})
        component = source.get('component', 'unattributed_wire')
        parts = item.get('content', [])
        if isinstance(parts, str):parts = [parts]
        if not isinstance(parts, list):parts = [parts]
        text_tokens = images = unknown = 0
        for part in parts:
            if isinstance(part, str):text_tokens += count(part)
            elif isinstance(part, dict) and part.get('type') in {'text','input_text','output_text'}:
                text_tokens += count(part.get('text', ''))
            elif isinstance(part, dict) and part.get('type') in {'image_url','input_image'}:images += 1
            else:unknown += 1
        noncontent = {key:value for key,value in item.items() if key not in {'content', 'role'}}
        if noncontent:
            text_tokens += count(json.dumps(noncontent, ensure_ascii=False, sort_keys=True))
            if noncontent.get('type') not in {None, 'message', 'function_call', 'function_call_output', 'configuration_update'}:
                unknown += 1
        framing = 4 + count(str(item.get('role', '')))
        row = dict(position=totals['messages'], component=component, content_digest=digest,
                   source_id=identifier(source.get('source_id')), message_id=identifier(source.get('message_id')),
                   exemption=identifier(source.get('exemption')),
                   text_tokens=text_tokens, framing_tokens=framing, images=images, unknown_parts=unknown)
        for field in ('source_digest','attachment_text_digest','attachment_mode','read_source_version','read_content_sha256',
                      'archive_reference_id','archive_conversation_id','archive_segment_id','archive_event_range',
                      'archive_read_source_version','archive_read_content_sha256',
                      'card_source_revision','card_projection_view','card_projection_digest','card_completion_source'):
            if source.get(field):row[field]=identifier(source[field])
        totals['messages'] += 1
        for key in ('text_tokens','framing_tokens','images','unknown_parts'):totals[key] += row[key]
        group = components.setdefault(component, dict(messages=0,text_tokens=0,framing_tokens=0,images=0,unknown_parts=0))
        group['messages'] += 1
        for key in ('text_tokens','framing_tokens','images','unknown_parts'):group[key] += row[key]
        if len(rows) < MAX_ROWS:rows.append(row)
    for name, value in extras:
        if value is None:continue
        cost = count(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True))
        components[name] = dict(messages=0,text_tokens=cost,framing_tokens=0,images=0,unknown_parts=0)
        totals['text_tokens'] += cost
    totals['framing_tokens'] += 3
    inherited = bool(payload.get('previous_response_id') or payload.get('conversation'))
    input_estimate = totals['text_tokens'] + totals['framing_tokens']
    complete_estimate = tokenization_complete and not totals['images'] and not totals['unknown_parts'] and not inherited
    output = next((natural(payload[key]) for key in ('max_output_tokens','max_completion_tokens','max_tokens')
                   if key in payload and natural(payload[key]) is not None), None)
    return dict(model=model, payload_digest=fingerprint(payload), input_digest=fingerprint(items),
        components=components, rows=rows, rows_omitted=max(0, totals['messages']-len(rows)),
        **totals, text_estimate=input_estimate, estimated_input_tokens=input_estimate if complete_estimate else None,
        tokenizer=method, tokenization_complete=tokenization_complete, inherited_context_unknown=inherited,
        output_limit=output, image_tokens=None if totals['images'] else 0,
        unknown_reason=('Image/other/inherited context costs or text-count coverage are unknown.' if not complete_estimate else ''),
        note='Counts describe this request, not the current editable conversation. Local estimates include approximate message framing; provider usage is authoritative when reported.')


class RequestAccounting:
    def __init__(self, payload, *, request_id, task_id='', purpose='turn', sources=(), assembled=None, limits='{}', advisory_percent=0):
        self.lock = threading.RLock()
        self.sources = copy.deepcopy(sources)
        self.limits = json.loads(normalize_limits(limits))
        prepared = (copy.deepcopy(assembled) if assembled and assembled.get('payload_digest')==fingerprint(payload)
                    else inspect_payload(payload,self.sources))
        prepared.pop('selection',None)  # One authoritative selection snapshot, not copies in every transport stage.
        prepared.pop('init_lineage',None)
        prepared.pop('navigation_context',None)
        prepared.pop('horizon_context',None)
        self.data = dict(schema=SCHEMA, request_id=identifier(request_id), task_id=identifier(task_id), purpose=purpose,
            prepared_at=time.time(), closed=False, mode='request', prepared=prepared,
            assembled=copy.deepcopy(assembled),
            wire=None, attempts=0, usage=None, advisory_percent=advisory_percent, automatic_compaction=False)

    def attempt(self, payload):
        with self.lock:
            if self.data['closed']:return
            prepared = self.data['prepared']
        snapshot = (copy.deepcopy(prepared) if prepared['payload_digest']==fingerprint(payload)
                    else inspect_payload(payload, self.sources))
        with self.lock:
            if not self.data['closed']:
                self.data.update(wire=snapshot, attempts=self.data['attempts']+1, dispatched_at=time.time())
                self.data['wire_accounting_failed'] = False
                self.data.pop('accounting_error',None)
                self.data['usage'] = None  # A previous auth attempt is not usage for this request.

    def response(self, body):
        if not isinstance(body, dict) or not isinstance(body.get('usage'), dict):return
        usage = body['usage']
        prompt = natural(usage.get('input_tokens', usage.get('prompt_tokens')))
        output = natural(usage.get('output_tokens', usage.get('completion_tokens')))
        details = usage.get('input_tokens_details', usage.get('prompt_tokens_details')) or {}
        cached = natural(details.get('cached_tokens')) if isinstance(details, dict) else None
        with self.lock:
            if not self.data['closed']:
                self.data.update(usage=dict(input_tokens=prompt, output_tokens=output, cached_tokens=cached,
                    provider_model=identifier(body.get('model')), received_at=time.time(),
                    note='Provider reported. Cached tokens remain part of input; not subtracted.'))

    def fail(self, stage, error, model=None):
        """Keep diagnostic failures visible without interrupting transport or inventing counts."""
        with self.lock:
            if not self.data['closed']:
                self.data['accounting_error'] = dict(stage=identifier(stage), error=identifier(error))
                if stage == 'wire':
                    self.data.update(wire=None, usage=None, wire_accounting_failed=True, failed_wire_model=identifier(model))

    def close(self):
        with self.lock:self.data['closed'] = True

    def snapshot(self):
        with self.lock:data = copy.deepcopy(self.data)
        if (data.get('assembled') or {}).get('selection'):
            from aurora_context_selection import annotate_wire
            data['assembled']['selection']=annotate_wire(data['assembled']['selection'],data['wire'],failed=data.get('wire_accounting_failed',False))
        active = data['wire'] or data['prepared']
        if data.get('wire_accounting_failed'):
            active=dict(active,model=data.get('failed_wire_model',''),output_limit=None)
        declaration = self.limits.get(active['model'], {})
        capacity = declaration.get('context_tokens')
        reserve = declaration.get('output_reserve', active['output_limit'])
        usage = data['usage'] or {}
        tokens = usage.get('input_tokens')
        basis = 'provider_reported' if tokens is not None else 'local_estimate'
        if tokens is None and not data.get('wire_accounting_failed'):tokens = active['estimated_input_tokens']
        if tokens is None:basis = 'unknown'
        usable = capacity-reserve if capacity is not None and reserve is not None and reserve < capacity else None
        threshold = usable*data['advisory_percent']/100 if usable is not None and data['advisory_percent'] else None
        data['fullness'] = dict(model=active['model'],capacity=capacity,capacity_source='operator per-model declaration' if capacity else 'unknown',
            capacity_declaration_digest=fingerprint(self.limits),capacity_provider_verified=False,
            provider_model=usage.get('provider_model',''),
            provider_model_matches_requested=(usage.get('provider_model')==active['model'] if usage.get('provider_model') else None),
            output_reserve=reserve,reserve_source='operator planning reserve' if 'output_reserve' in declaration else 'wire output limit' if data['wire'] else 'prepared output limit',
            input_tokens=tokens,basis=basis,input_percent=100*tokens/capacity if tokens is not None and capacity else None,
            available_input_budget=usable,headroom_tokens=usable-tokens if usable is not None and tokens is not None else None,
            advisory_threshold_tokens=threshold,advisory_progress_percent=100*tokens/threshold if tokens is not None and threshold else None,
            advisory_reached=tokens>=threshold if tokens is not None and threshold else None)
        return data


class AccountingLedger:
    def __init__(self):self.lock=threading.RLock(); self.records=deque(maxlen=12)
    def add(self, record):
        with self.lock:self.records.append(record)
    def snapshot(self):
        with self.lock:records=list(self.records)
        snapshots=[row.snapshot() for row in records]
        turn=next((row for row in reversed(snapshots) if row['purpose']=='turn'),None)
        return dict(schema=SCHEMA,latest=turn or (snapshots[-1] if snapshots else None),
                    recent=[dict(request_id=row['request_id'],purpose=row['purpose'],model=row['fullness']['model'],
                                 prepared_at=row['prepared_at'],closed=row['closed'],fullness=row['fullness']) for row in snapshots],
                    scope='Bounded session request metadata; no bodies, images, credentials or durable transcript.')


def format_accounting_status(snapshot):
    record=snapshot.get('latest')
    warning=' · Latest accounting failed: '+identifier(snapshot.get('diagnostic_error')) if snapshot.get('diagnostic_error') else ''
    if not record:
        state='disabled (legacy mode)' if snapshot.get('mode')=='legacy' else 'awaiting a request'
        return f'Request accounting: {state} · Model fill unknown · Auto-compaction off.'+warning
    fill=record['fullness']; tokens=fill['input_tokens']; percent=fill['input_percent']
    qualifier='reported' if fill['basis']=='provider_reported' else 'estimated' if fill['basis']=='local_estimate' else 'unknown'
    usage=f"{tokens:,} input tokens ({qualifier})" if tokens is not None else 'input tokens unknown (see Context accounting)'
    fraction=f" · {percent:.1f}% of {fill['capacity']:,} declared capacity" if percent is not None else ' · capacity/fullness unknown'
    headroom=f" · {fill['headroom_tokens']:,} input headroom" if fill['headroom_tokens'] is not None else ''
    progress=fill['advisory_progress_percent']
    advisory=(f" · advisory {progress:.0f}% of threshold" if progress is not None else ' · advisory unavailable' if record['advisory_percent'] else ' · advisory off')
    phase='wire accounting failed' if record.get('wire_accounting_failed') else 'wire observed' if record['wire'] else 'prepared; wire not observed'
    prefix='Legacy mode; historical snapshot. ' if snapshot.get('mode')=='legacy' else ''
    return prefix+f"Last {record['purpose']}: {fill['model']} · {usage}{fraction}{headroom}{advisory} · Auto-compaction off. ({phase}; snapshot, not live conversation.)"+warning


def format_accounting_details(snapshot):
    lines=[format_accounting_status(snapshot),'',
        'Capacity declarations and reserves apply to the exact requested model and are frozen for this request.',
        'Change context.accounting / context.model_limits / context.compaction_advisory_percent through shared Advanced settings or commands.',
        'Legacy disables new accounting for subsequent requests. Advisory never compacts. Cached tokens count toward context.',
        'Provider usage supplies total input after the response; local image costs and inherited server context remain unknown beforehand.',
        'Per-component numbers are local estimates. Do not subtract them from measured usage as if they were exact.', '']
    record=snapshot.get('latest') or {}
    horizon=(record.get('assembled') or {}).get('horizon_context')
    if horizon:
        from aurora_horizon_context import format_horizon_request
        lines += [format_horizon_request(horizon),'']
    projection=(record.get('assembled') or {}).get('card_projection')
    if projection:
        from aurora_card_projection import format_projection
        lines += [format_projection(projection),'']
    navigation=(record.get('assembled') or {}).get('navigation_context')
    if navigation:
        from aurora_navigation_context import format_navigation
        lines += [format_navigation(navigation),'']
    selection=(record.get('assembled') or {}).get('selection')
    if selection:
        from aurora_context_selection import format_selection
        lines += [format_selection(selection),'',selection.get('wire_scope',''),'']
    lineage=(record.get('assembled') or {}).get('init_lineage')
    if lineage:
        from aurora_init_lineage import format_init_lineage
        lines += [format_init_lineage(lineage),'']
    for stage in ('assembled','prepared','wire'):
        data=record.get(stage)
        if not data:continue
        lines += [stage.upper()+f" — {data['messages']} messages; {data['images']} images; {data['unknown_parts']} unknown parts",
                  f"Tokenizer: {data['tokenizer']}"]
        for component, counts in data['components'].items():
            lines.append(f"  {component}: ~{counts['text_tokens']+counts['framing_tokens']:,} text/framing tokens; {counts['images']} images")
    stats=snapshot.get('last_compaction')
    if stats:
        change=f"shrank by {stats['text_chars_saved']:,}" if stats['text_chars_saved']>=0 else f"grew by {-stats['text_chars_saved']:,}"
        lines += ['',f"Last committed compaction: {stats['removed_messages']} messages replaced; retained text {change} characters.",stats['scope']]
    return '\n'.join(lines)+'\n\nExact request metadata / identities:\n'+json.dumps(snapshot,ensure_ascii=False,indent=2)
