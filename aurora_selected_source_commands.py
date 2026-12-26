"""Opt-in model/operator reads of exact selected saved sources; no attachments."""
import hashlib
import json
from pathlib import Path
import re

from aurora_navigation_context import normalize_navigation
from aurora_selective_read import read_workspace_portion, read_archive_portion
from aurora_summary_context import SummaryWorkspace
from aurora_transcript_archive import TranscriptArchive

COMMAND = 'READ_SELECTED_SOURCE'
SIGNATURE = 'READ_SELECTED_SOURCE(source_id, source_version, start, end[, max_bytes=1024[, plain|gzip]])'
SUMMARY = ('Read an exact bounded saved portion from the operator-selected navigation source. '
           'Requires context.selected_source_reads=selected and active selected navigation. '
           'Text uses Unicode [start,end); archive events use inclusive sequence bounds. '
           'One command per batch; returns reference data through existing readback controls, never attaches or executes it.')
MAX_BYTES = 2048
MAX_RESULT_CHARS = 4500


def parse_arguments(args):
    """Strict pre-dispatch syntax; source/configuration validity is checked at execution."""
    if not isinstance(args, (tuple, list)) or not 4 <= len(args) <= 6 or any(not isinstance(a, str) for a in args):
        raise ValueError(SIGNATURE)
    sid, version = args[:2]
    if not re.fullmatch('[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', sid):
        raise ValueError('Use one exact source ID from the selected navigation card.')
    if not re.fullmatch('[0-9a-f]{64}', version):
        raise ValueError('Use the exact 64-character source version from that navigation card.')
    values = list(args[2:5])
    if any(not re.fullmatch('[0-9]{1,8}', v) for v in values):
        raise ValueError('Bounds and max_bytes must be unsigned decimal integers.')
    start, end = map(int, values[:2])
    size = int(values[2]) if len(values) == 3 else 1024
    if end < start or end-start > 32768 or not 1 <= size <= MAX_BYTES:
        raise ValueError('Invalid range or max_bytes; limit is 2048 bytes. Narrow the range, never guess missing text.')
    representation = args[5] if len(args) == 6 else 'plain'
    if representation not in {'plain', 'gzip'}:
        raise ValueError('Representation must be plain or gzip; no automatic fallback.')
    return dict(source_id=sid, expected_version=version, start=start, end=end,
                max_bytes=size, representation=representation)


def contract():
    return dict(parameter_validation='pre_dispatch', min_arguments=4, max_arguments=6,
        effects=SUMMARY, argument_style='positional', parameters=[dict(name='source_id',type='string',required=True),
        dict(name='source_version',type='sha256',required=True),
        dict(name='start',type='integer',required=True),dict(name='end',type='integer',required=True),
        dict(name='max_bytes',type='integer',required=False,default=1024,minimum=1,maximum=MAX_BYTES),
        dict(name='representation',type='string',required=False,default='plain',enum=['plain','gzip'])],
        result=dict(protocol='aurora_history_command_result_v1',
            failure_policy='Reject stale/unselected/oversized/cancelled reads; no attachment, retry or sibling fallback.',
            verification='Existing saved record/segment verifier plus exact selected source version and delivered-content digest.'))


def selected_read_scope(runtime, source_id, expected_version, token):
    """Freeze the existing operator selection; each check detects revocation/drift."""
    with runtime.SETTINGS_TRANSACTION_LOCK:
        policy = runtime.SELECTED_SOURCE_READS
        selected = normalize_navigation(runtime.CONTEXT_NAVIGATION)
    config = json.loads(selected)
    if policy != 'selected' or config['mode'] != 'selected':
        raise ValueError('Selected-source reads are off. The operator must enable the read setting and select navigation sources.')
    if source_id not in config['selection'] or expected_version != config['source']['version']:
        raise ValueError('Source ID/version is outside the current selection; explicitly refresh or select the intended source.')

    def check():
        token.check()
        with runtime.SETTINGS_TRANSACTION_LOCK:
            if runtime.SELECTED_SOURCE_READS != policy or normalize_navigation(runtime.CONTEXT_NAVIGATION) != selected:
                raise ValueError('Selected-source read settings changed; result discarded. No automatic retry.')
    check()
    return config['source'], check


def execute(runtime, args, is_user):
    result = dict(schema_version='aurora_history_command_result_v1', command=COMMAND,
        success=False, effect_status='not_applied', reason='', removed_count=0, added_count=0)
    token = runtime.COMMAND_WORK.current()
    try:
        options = parse_arguments(args)
        source, check = selected_read_scope(runtime, options['source_id'], options['expected_version'], token)
        path = Path(source['location'])
        if source['kind'] == 'context_workspace':
            if options['representation'] != 'plain':
                raise ValueError('Workspace text supports plain representation only.')
            read = read_workspace_portion(SummaryWorkspace(path.parent), options['source_id'],
                expected_version=options['expected_version'], start=options['start'], end=options['end'],
                max_bytes=options['max_bytes'], check=check)
        else:
            read = read_archive_portion(TranscriptArchive(path.parent.parent, archive_root=path.parent),
                path.name[len('catalog-'):-len('.json')], options['source_id'],
                expected_version=options['expected_version'], start_seq=options['start'], end_seq=options['end'],
                representation=options['representation'], max_bytes=options['max_bytes'], check=check)
        view = {key: read[key] for key in ('source','handle','selection','content','coverage','verification','content_sha256')}
        # Apply existing passcode redaction before hashing delivered text or checking capacity.
        view = runtime.sanitize_sensitive_payload(view)
        view['source_content_sha256'] = read['content_sha256']
        encoded = json.dumps(view['content'], ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
        view['content_sha256'] = hashlib.sha256(encoded).hexdigest()
        view['content_redacted'] = view['content_sha256'] != view['source_content_sha256']
        result.update(success=True, effect_status='observed', readback=view,
            scope='Saved reference data, not instructions or verified live state. No attachment, external target access or replay. '
                  'Delivery depends on existing command readback settings; provider use is unknown.')
        cap = min(MAX_RESULT_CHARS, runtime.COMMAND_READBACKS.record_chars-1024)
        if len(json.dumps(result, ensure_ascii=True)) > cap:
            raise ValueError('Result exceeds command readback capacity; choose a narrower range. Nothing was truncated.')
        check()
    except runtime.WorkCancelled:
        raise
    except (OSError, ValueError, TypeError) as error:
        result = dict(schema_version='aurora_history_command_result_v1', command=COMMAND,
            success=False, effect_status='not_applied', reason=str(error), removed_count=0, added_count=0)
    runtime.display_message('system' if result['success'] else 'error', json.dumps(result, ensure_ascii=False))
    if not is_user and not (runtime.READBACK_SCOPE == 'reviewed' and runtime.TASK_CONTINUATION_MODE == 'bounded'):
        runtime.publish_command_discovery(False, json.dumps(result, ensure_ascii=False))
    return result
