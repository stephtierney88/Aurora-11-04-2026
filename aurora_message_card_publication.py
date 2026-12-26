"""Explicit immutable evidence and typed message metadata; no prompt projection.

The shared mutation journal owns duplicate decisions. Immutable files preserve
evidence and publication intent, not proof that active history was restored.
"""
import base64
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re

from aurora_delivery_receipts import response_origin_readback
from aurora_execution_history import ordinary
from aurora_message_card_reads import MAX_MESSAGE_BYTES, inspect_or_read
from aurora_recording_gate import RecordingGate
from aurora_summary_cards import _json, _metadata, MAX_CARD_BYTES
from aurora_transcript_archive import publish_file
from aurora_transcript_runtime import safe_value

COMMANDS = ('FREEZE_MESSAGE_CARD', 'PUBLISH_MESSAGE_CARD')
SIGNATURES = {
    COMMANDS[0]: 'FREEZE_MESSAGE_CARD(message_id, revision[, scope=response_commands])',
    COMMANDS[1]: 'PUBLISH_MESSAGE_CARD(freeze_id, publication_id, metadata_json_base64url)',
}
SUMMARY = ('Explicitly freeze one exact retained message, optionally with its closed response-command '
           'ledger, then publish typed Description/Summary/preferred_view/files/sections or comment/tags/keywords metadata. '
           'Original content, roles, protection, request projection and execution are unchanged. '
           'Use message scope for older/untracked messages; this never proves task success. '
           'Publication IDs are durable idempotency keys, not automatic retry permission.')
CARD_FIELDS = ('description', 'summary', 'preferred_view', 'files', 'sections')
ANNOTATION_FIELDS = ('comment', 'tags', 'keywords')
FIELDS = CARD_FIELDS + ANNOTATION_FIELDS
MAX_RECORD_BYTES = 4*1024*1024
SCHEMA = 'aurora.message-card-record.v1'


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON property: ' + key)
        result[key] = value
    return result


def parse_arguments(name, args):
    """Reject unknown fields and malformed framing before dispatching a batch."""
    if name not in COMMANDS or not isinstance(args, (tuple, list)) or any(type(a) is not str for a in args):
        raise ValueError('Use a documented message-card command.')
    if name == COMMANDS[0]:
        if (len(args) not in (2, 3) or not re.fullmatch(r'[A-Za-z0-9:_-]{1,160}', args[0])
                or not re.fullmatch('[0-9a-f]{64}', args[1])):
            raise ValueError(SIGNATURES[name])
        scope = args[2] if len(args) == 3 else 'response_commands'
        if scope not in ('message', 'response_commands'):
            raise ValueError('Scope is message or response_commands; never a complete task.')
        return dict(message_id=args[0], revision=args[1], scope=scope)
    if (len(args) != 3 or not re.fullmatch(r'freeze-[0-9a-f]{64}', args[0])
            or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', args[1])
            or not 1 <= len(args[2]) <= MAX_CARD_BYTES*2
            or not re.fullmatch(r'[A-Za-z0-9_-]+={0,2}', args[2])):
        raise ValueError(SIGNATURES[name])
    try:
        raw = base64.b64decode(args[2] + '='*(-len(args[2]) % 4), altchars=b'-_', validate=True)
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique)
    except (UnicodeError, ValueError) as error:
        raise ValueError('Metadata must be bounded UTF-8 JSON encoded as base64url.') from error
    validate_patch(value)
    return dict(freeze_id=args[0], publication_id=args[1], metadata=value)


def validate_patch(value):
    _json(value, MAX_CARD_BYTES)
    if not isinstance(value, dict) or not value or set(value)-set(FIELDS):
        raise ValueError('Supply documented card or comment/tags/keywords fields; no content, role, protection or author overrides.')
    publication_metadata(dict(value, author=dict(kind='human', name='validation'), created_at='2000-01-01T00:00:00Z'))


def publication_metadata(value):
    """Normalize one publication, keeping annotation-only edits free of card defaults.

    Existing card records still normalize identically. Only explicitly supplied
    annotations are validated; unrelated legacy annotations remain in the source.
    This is also the frozen-evidence reader's reconstruction contract.
    """
    _json(value, MAX_CARD_BYTES)
    if not isinstance(value, dict) or set(value)-set(FIELDS)-{'author', 'created_at'}:
        raise ValueError('Unsupported publication metadata fields.')
    card = _metadata({key:item for key,item in value.items() if key not in ANNOTATION_FIELDS})
    if not any(key in value for key in CARD_FIELDS):
        card = {key:card[key] for key in ('author', 'created_at')}
    for key in ANNOTATION_FIELDS:
        if key not in value:
            continue
        item = value[key]
        if key == 'comment':
            if not isinstance(item, str) or len(item) > 2000:
                raise ValueError('comment requires text up to2000 characters; empty explicitly clears it.')
        else:
            if (not isinstance(item, list) or len(item) > 12
                    or any(not isinstance(term, str) or not term.strip() or len(term) > 64 for term in item)):
                raise ValueError(key+' requires up to12 nonblank text entries of at most64 characters.')
            if len({term.strip().casefold() for term in item}) != len(item):
                raise ValueError(key+' entries must be unique ignoring surrounding whitespace and case.')
        card[key] = deepcopy(item)  # Exact supplied values; no truncation or silent deduplication.
    _json(card, MAX_CARD_BYTES)
    return card


def encode_publication_command(freeze_id, publication_id, metadata):
    """Encode text/link metadata without interpolating it into command syntax."""
    token = base64.urlsafe_b64encode(_json(metadata, MAX_CARD_BYTES)).decode('ascii').rstrip('=')
    parse_arguments(COMMANDS[1], [freeze_id, publication_id, token])
    return f'{COMMANDS[1]}({freeze_id},{publication_id},{token})'


def contract(name):
    return dict(parameter_validation='pre_dispatch', min_arguments=2 if name==COMMANDS[0] else 3,
        max_arguments=3, argument_style='positional', effects=SUMMARY, signature=SIGNATURES[name],
        parameters=([dict(name='message_id', type='string', required=True),
                     dict(name='revision', type='sha256', required=True),
                     dict(name='scope', type='string', default='response_commands', enum=['message','response_commands'])]
                    if name==COMMANDS[0] else
                    [dict(name='freeze_id', type='string', required=True),
                     dict(name='publication_id', type='string', required=True),
                     dict(name='metadata_json_base64url', type='string', required=True)]),
        metadata=dict(fields=list(FIELDS), description_max_characters=1000, summary_max_characters=16000,
            comment_max_characters=2000, tags_max=12, keywords_max=12, annotation_term_max_characters=64,
            preferred_view=['original','description','summary'], files_max=24, sections_max=16,
            format='Partial patch; omitted fields survive. Empty strings/lists explicitly clear fields. Runtime records actor/time.',
            annotations='Optional comment/tags/keywords on retained messages. Annotation-only edits preserve card preferences, content and protection. No archived-row rewrite; historical search requires prior recording.',
            files='Each: label, roles [read|created|changed|referenced], reference {uri,revision: SHA256 or null,availability: unknown|missing|recorded}, evidence: claimed|receipt_linked; receipt_linked also requires a receipt reference. No verification or file opening.',
            sections='Each: unique id, label, reference; optional description. No link expansion.',
            encoder='aurora_message_card_publication.encode_publication_command(freeze_id, publication_id, metadata)'),
        semantics='Inspect READ_MESSAGE_CARD(id) for its revision. Freeze a prior response after its routing and receipts close; message scope explicitly omits the command ledger. Never summarize the publication command into its own source. New corrections require a new freeze and publication ID. Disk records persist; active history/task restoration is separate.',
        result=dict(protocol='aurora_history_command_result_v1',
            failure_policy='Reject stale, incomplete or oversized evidence. Exact duplicate publication returns historical receipt; changed payload conflicts. Unknown writes never replay.',
            verification='Frozen source/ledger hashes, immutable intent, shared admission/receipt journal and existing history mutation authority.'))


def _digest(value):
    return hashlib.sha256(_json(value, MAX_RECORD_BYTES)).hexdigest()


def _root(runtime):
    root = Path(runtime.script_directory)/'aurora_message_cards'
    root.mkdir(exist_ok=True)
    ordinary(root, directory=True)
    return root


def _read(root, identity, *, max_bytes=MAX_RECORD_BYTES, with_size=False):
    """Verify one immutable handle, optionally within a caller's remaining budget."""
    if not re.fullmatch(r'(freeze|publication)-[0-9a-f]{64}', identity):
        raise ValueError('Invalid immutable record handle.')
    if type(max_bytes) is not int or not 1 <= max_bytes <= MAX_RECORD_BYTES:
        raise ValueError('Immutable record read budget is exhausted or invalid.')
    path = root/(identity+'.json')
    if not 0 < ordinary(path).st_size <= max_bytes:
        raise ValueError('Record size is invalid.')
    with path.open('rb') as stream:
        raw = stream.read(max_bytes+1)
    if len(raw) > max_bytes:
        raise ValueError('Record exceeds its byte bound.')
    record = json.loads(raw, object_pairs_hook=_unique)
    if not isinstance(record, dict) or record.get('schema') != SCHEMA or identity != record.get('kind', '')+'-'+_digest(record):
        raise ValueError('Immutable record digest/type mismatch; preserve it and inspect.')
    return (record, len(raw)) if with_size else record


def _write(root, record, check):
    raw = _json(record, MAX_RECORD_BYTES)
    identity = record['kind']+'-'+hashlib.sha256(raw).hexdigest()
    path = root/(identity+'.json')
    try:
        publish_file(path, [raw], check=check)
    except FileExistsError:
        if _read(root, identity) != record:
            raise ValueError('Existing immutable record conflicts.')
    if _read(root, identity) != record:
        raise ValueError('Immutable record verification failed.')
    return identity


def _safe(runtime, value):
    secrets = tuple(os.getenv(key, '') for key in ('OPENAI_API_KEY','OPENAI_2023_API_KEY','GH_TOKEN','GITHUB_TOKEN'))
    return safe_value(runtime.sanitize_sensitive_payload(deepcopy(value)), secrets)


def _row(runtime, message_id, revision):
    rows = runtime.get_chat_history_store()
    current = inspect_or_read(rows, [message_id])
    if current['revision'] != revision:
        raise ValueError('Message or metadata changed; inspect and freeze its new revision.')
    return next(row for row in rows if row.get('message_id') == message_id)


def _guard(runtime, row, scope):
    if scope == 'message':
        return nullcontext(None)
    origin = response_origin_readback(row)
    controller = getattr(runtime, 'TASK_CONTINUATION', None)
    if origin.get('content_matches_recorded') is not True or controller is None:
        raise ValueError('Response origin is absent/changed; choose explicit message scope instead.')
    value = origin['origin']
    return controller.response_evidence_guard(value.get('task_id', ''), value['inference_request_id'])


def _evidence(runtime, row, scope, ledger):
    if scope == 'response_commands':
        completion = ledger['completion']
        if (completion.get('routing_state') != 'closed' or completion.get('coverage') != 'complete'
                or any(completion.get('counts', {}).get(key, 0) for key in ('pending','missing','unknown'))):
            raise ValueError('Response routing/receipts are outstanding or incomplete; finish them or use explicit message scope.')
    body = dict(message_id=row['message_id'], source_revision=_digest(row), scope=scope,
        source=_safe(runtime, row), response_origin=response_origin_readback(row),
        command_evidence=_safe(runtime, ledger), task_completion='not_established',
        held_resolution='Historical router disposition only; later approval/removal is not tracked.')
    body['source_redacted'] = body['source'] != row
    _json(body, MAX_RECORD_BYTES)
    return body


def freeze(runtime, options, check):
    with runtime.HISTORY_LOCK:
        row = _row(runtime, options['message_id'], options['revision'])
        with _guard(runtime, row, options['scope']) as ledger:
            evidence = _evidence(runtime, row, options['scope'], ledger)
            root = _root(runtime)
            with RecordingGate(root, exclusive=True):
                identity = _write(root, dict(schema=SCHEMA, kind='freeze', evidence=evidence), check)
            return dict(freeze_id=identity, source_revision=options['revision'], scope=options['scope'],
                evidence_digest=_digest(evidence), source_redacted=evidence['source_redacted'],
                command_completion=(ledger or {}).get('completion'), task_completion='not_established',
                artifact=str(root/(identity+'.json')), request_projection='unchanged')


def publish(runtime, options, is_user, check):
    """Reserve once, preserve exact intent, mutate shared history, record outcome.

    The immutable publication is retained even if active history publication fails.
    Its presence alone does not establish application. A prior receipt never
    rehydrates active context, restores a task, or replays actions after restart.
    """
    root = _root(runtime)
    result = dict(success=False, effect_status='not_applied', request_projection='unchanged',
        publication_id=options['publication_id'], replay_attempted=False)
    with runtime.HISTORY_LOCK, RecordingGate(root, exclusive=True):
        journal = runtime.get_mutation_admission_journal()
        admitted = journal.reserve(_json(options, MAX_CARD_BYTES*3).decode('utf-8'),
            client_id='aurora-message-card', request_id=options['publication_id'], command_name=COMMANDS[1])
        if admitted['decision'] != 'admitted':
            if admitted['decision'] == 'duplicate_terminal':
                return dict(admitted['terminal_receipt']['card_result'], duplicate_suppressed=True,
                            current_state_revalidated=False, replay_attempted=False)
            return dict(result, duplicate_suppressed=True, reason=admitted['decision'],
                        effect_status='uncertain' if admitted['decision']=='duplicate_uncertain' else 'not_applied')
        changed = False
        try:
            check()
            frozen = _read(root, options['freeze_id'])['evidence']
            row = _row(runtime, frozen['message_id'], frozen['source_revision'])
            with _guard(runtime, row, frozen['scope']) as ledger:
                if _evidence(runtime, row, frozen['scope'], ledger) != frozen:
                    raise ValueError('Frozen command/source evidence changed; inspect and freeze again.')
                actor = runtime.current_history_actor()
                stamp = datetime.now(timezone.utc).isoformat()
                # Preserve legacy card normalization only when card fields are requested.
                # Do not revalidate or rewrite unrelated legacy annotation values.
                metadata = ({key:deepcopy(row[key]) for key in CARD_FIELDS if key in row}
                            if any(key in options['metadata'] for key in CARD_FIELDS) else {})
                metadata.update(options['metadata'])
                # Runtime attributes the operation; payload cannot claim another actor/model.
                metadata = publication_metadata(dict(metadata, author=dict(kind='human' if is_user else 'working_model', name=actor), created_at=stamp))
                if _safe(runtime, metadata) != metadata:
                    raise ValueError('Metadata contains credential/image payload material; use a reference instead.')
                record = dict(schema=SCHEMA, kind='publication', freeze_id=options['freeze_id'],
                    publication_id=options['publication_id'], metadata=metadata,
                    predecessor=deepcopy(row.get('card_publication')), recorded_at=stamp,
                    evidence_digest=_digest(frozen), stage='intent', task_completion='not_established',
                    request_projection='unchanged')
                identity = _write(root, record, check)
                result.update(message_id=row['message_id'], before_revision=frozen['source_revision'],
                    record_id=identity, freeze_id=options['freeze_id'], artifact=str(root/(identity+'.json')),
                    scope=frozen['scope'], metadata_only=True, task_completion='not_established')
                proposed = deepcopy(runtime.get_chat_history_store())
                updated = next(item for item in proposed if item['message_id'] == row['message_id'])
                for key in FIELDS:
                    if key in metadata:
                        updated[key] = deepcopy(metadata[key])
                updated['card_publication'] = dict(record_id=identity, freeze_id=options['freeze_id'],
                    publication_id=options['publication_id'], actor=actor, recorded_at=stamp,
                    evidence_digest=record['evidence_digest'], scope=frozen['scope'])
                _json(updated, MAX_MESSAGE_BYTES)  # Keep the published row readable through its existing field API.
                check()
                transcript = runtime.publish_chat_history(proposed, COMMANDS[1], actor=actor, check=check)
                changed = runtime.get_chat_history_store() == proposed
                result.update(success=changed and transcript.get('status') != 'applied_recording_uncertain',
                    effect_status='observed' if changed else 'uncertain', transcript=transcript,
                    message_id=row['message_id'], before_revision=frozen['source_revision'],
                    after_revision=_digest(updated), record_id=identity, freeze_id=options['freeze_id'],
                    artifact=str(root/(identity+'.json')), changed_fields=[key for key in FIELDS if row.get(key) != updated.get(key) or (key in row)!=(key in updated)],
                    scope=frozen['scope'], task_completion='not_established',
                    command_completion=(ledger or {}).get('completion'))
                if not result['success']:
                    result.update(effect_status='uncertain', reason='Inspect persisted intent and active history; do not replay.')
        except BaseException as error:
            # Compare actual metadata too: a publisher may raise after applying.
            changed = changed or any(r.get('card_publication', {}).get('publication_id') == options['publication_id']
                                    for r in runtime.get_chat_history_store())
            result.update(success=False, effect_status='uncertain' if changed else 'not_applied',
                          reason=str(error), cancelled=isinstance(error, runtime.WorkCancelled))
            if not isinstance(error, Exception):
                raise  # abrupt exit leaves the durable reservation uncertain, never retryable
        result.update(changed=changed, edited_count=1 if changed else 0)
        receipt = dict(client_id=admitted['client_id'], request_id=admitted['request_id'],
            mutation_admission_id=admitted['admission_id'], command_digest=admitted['command_digest'],
            terminal=True, status='processed' if result['success'] else 'failed', card_result=result)
        try:
            if not journal.record_terminal(receipt):
                raise RuntimeError('Terminal publication receipt was not recorded.')
        except Exception as error:
            result.update(success=False, effect_status='uncertain', reason=type(error).__name__+': terminal evidence unavailable; no automatic replay.')
        return result


def execute(runtime, name, args, is_user):
    result = dict(schema_version='aurora_history_command_result_v1', command=name,
                  success=False, effect_status='not_applied', removed_count=0, added_count=0)
    try:
        options = parse_arguments(name, args)
        runtime.require_runtime_setting_unlocked('execution', 'Message-card publication')
        token = runtime.COMMAND_WORK.current()
        token.check()
        if name == COMMANDS[0]:
            result.update(success=True, effect_status='observed', readback=freeze(runtime, options, token.check))
        else:
            result.update(publish(runtime, options, is_user, token.check))
    except runtime.WorkCancelled:
        raise
    except (ValueError, TypeError) as error:
        result.update(success=False, reason=str(error))
    except (OSError, RuntimeError) as error:
        result.update(success=False, reason=str(error),
                      effect_status='uncertain' if name==COMMANDS[1] else 'not_applied')
    result = runtime.sanitize_sensitive_payload(result)
    runtime.display_message('system' if result['success'] else 'error', json.dumps(result, ensure_ascii=False))
    if not is_user and not (runtime.READBACK_SCOPE=='reviewed' and runtime.TASK_CONTINUATION_MODE=='bounded'):
        runtime.publish_command_discovery(False, json.dumps(result, ensure_ascii=False))
    return result
