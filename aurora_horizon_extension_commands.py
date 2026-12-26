"""Strict G2 command framing; admission, current settings and sources stay runtime-owned."""
import base64
import json
import re

from aurora_horizon_publication import validate_extension_operation

COMMANDS = frozenset({'SHOW_EXTENDED_HORIZONS', 'UPDATE_HORIZON_EXTENSION',
                      'SAVE_HORIZON_BUNDLE', 'LOAD_HORIZON_EXTENSION', 'PREVIEW_HORIZON_CONTEXT'})
SIGNATURES = {
    'SHOW_EXTENDED_HORIZONS': 'SHOW_EXTENDED_HORIZONS([full|collapsed, offset=0, limit=20])',
    'PREVIEW_HORIZON_CONTEXT': 'PREVIEW_HORIZON_CONTEXT([full|collapsed, rows_per_bucket=5, max_chars=8000])',
    'UPDATE_HORIZON_EXTENSION': 'UPDATE_HORIZON_EXTENSION(operation_json_base64url, snapshot_version)',
    'SAVE_HORIZON_BUNDLE': 'SAVE_HORIZON_BUNDLE("new_path", snapshot_version)',
    'LOAD_HORIZON_EXTENSION': 'LOAD_HORIZON_EXTENSION("path", file_sha256, snapshot_version)',
}
SUMMARY = ('Optional near/extra-long memory; old four-horizon commands remain. Inspect current source, '
           'then use exact snapshot versions. No scheduling or prompt inclusion. Explicit rich saves only.')
MAX_OPERATION_BYTES = 48 * 1024


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result: raise ValueError('Duplicate operation JSON field.')
        result[key] = value
    return result


def parse_extension_arguments(name, args):
    if name not in COMMANDS or not isinstance(args, (tuple, list)) or any(
            not isinstance(x, str) or '\x00' in x for x in args):
        raise ValueError('Expected a known extension command and text arguments without NUL.')
    if name in ('SHOW_EXTENDED_HORIZONS', 'PREVIEW_HORIZON_CONTEXT'):
        if len(args) > 3 or (args and args[0] not in ('full', 'collapsed')):
            raise ValueError(SIGNATURES[name])
        if any(not re.fullmatch(r'[0-9]{1,8}', x) for x in args[1:]):
            raise ValueError('Use unsigned page integers.')
        if name == 'PREVIEW_HORIZON_CONTEXT':
            from aurora_horizon_context import validate_context_options
            return validate_context_options(view=args[0] if args else 'full',
                rows_per_bucket=int(args[1]) if len(args)>1 else 5,
                max_chars=int(args[2]) if len(args)>2 else 8000)
        offset = int(args[1]) if len(args) > 1 else 0
        limit = int(args[2]) if len(args) > 2 else 20
        if not 1 <= limit <= 200: raise ValueError('Page limit is 1..200.')
        return dict(view=args[0] if args else 'full', offset=offset, limit=limit)
    count = 3 if name == 'LOAD_HORIZON_EXTENSION' else 2
    if len(args) != count or not re.fullmatch(r'[0-9a-f]{64}', args[-1]):
        raise ValueError(SIGNATURES[name])
    result = dict(expected_snapshot_version=args[-1])
    if name != 'UPDATE_HORIZON_EXTENSION':
        if not args[0].strip() or len(args[0]) > 4096 or any(c in args[0] for c in '\r\n'):
            raise ValueError('Use one explicit bounded file path.')
        result['path'] = args[0]
        if name == 'LOAD_HORIZON_EXTENSION':
            if not re.fullmatch(r'[0-9a-f]{64}', args[1]): raise ValueError('Exact file SHA256 required.')
            result['file_sha256'] = args[1]
        return result
    token = args[0]
    if len(token) > 65536 or not re.fullmatch(r'[A-Za-z0-9_-]+={0,2}', token):
        raise ValueError('Use bounded base64url operation JSON.')
    try:
        raw = base64.b64decode(token + '=' * (-len(token) % 4), altchars=b'-_', validate=True)
        if len(raw) > MAX_OPERATION_BYTES: raise ValueError('Operation exceeds 48 KiB.')
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique_object)
        json.dumps(value, allow_nan=False)
        result['operation'] = validate_extension_operation(value)
        if any(isinstance(x, str) and '\x00' in x for x in result['operation'].values()):
            raise ValueError('Operation contains NUL.')
    except (ValueError, TypeError, UnicodeError, RecursionError) as error:
        raise ValueError('Invalid extension operation: ' + str(error)) from error
    return result


def encode_extension_update(operation, snapshot_version):
    operation = validate_extension_operation(operation)
    raw = json.dumps(operation, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    token = base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')
    parse_extension_arguments('UPDATE_HORIZON_EXTENSION', [token, snapshot_version])
    return f'UPDATE_HORIZON_EXTENSION({token},{snapshot_version})'


def extension_contract(name):
    preview = name == 'PREVIEW_HORIZON_CONTEXT'
    read = name == 'SHOW_EXTENDED_HORIZONS' or preview
    names = (['view', 'rows_per_bucket', 'max_chars'] if preview else
             ['view', 'offset', 'limit'] if read else ['operation_json_base64url', 'snapshot_version']
             if name == 'UPDATE_HORIZON_EXTENSION' else ['path', 'file_sha256', 'snapshot_version']
             if name == 'LOAD_HORIZON_EXTENSION' else ['path', 'snapshot_version'])
    parameters = [dict(name=key, type='integer' if key in ('offset', 'limit', 'rows_per_bucket', 'max_chars') else 'string', required=not read)
                  for key in names]
    if read:
        for parameter, default in zip(parameters, ['full', 5, 8000] if preview else ['full', 0, 20]): parameter['default'] = default
    return dict(parameter_validation='pre_dispatch', argument_style='positional',
        parameters=parameters,
        min_arguments=0 if read else 3 if name == 'LOAD_HORIZON_EXTENSION' else 2,
        max_arguments=3 if read or name == 'LOAD_HORIZON_EXTENSION' else 2,
        effects=SUMMARY, semantics=(SIGNATURES[name] + '. Writes/import require operator-enabled goals.horizon_extension. '
            'Inspect/read-only rich save work while disabled. Updates accept one exact append/edit/link/delete/clear object; '
            'caps never evict. Save creates only. Load replaces extension only, preserves four stores and rotates edit epoch; '
            'requires exact file bytes and current snapshot. SAVE_TASKS/LOAD_TASKS stay old formats and omit/retain extension. '
            'Inspection limits text to1000 characters per row with omission counts; rich files retain full text. '
            'Context preview renders complete rows within a separate 0..32 display-bucket cap and 512..64000-character '
            'budget; exact disabled/cap/budget omissions and candidate-only accounting. It never activates inclusion.'),
        result=dict(protocol='aurora_memory_command_result_v1', receipt_field='memory_command_results',
            failure_policy='Malformed/stale/cancelled preparation has no effect and stops batch tail. '
                'Uncertain file/publication failure never auto-replays. Existing shared admission suppresses duplicate requests.'))
