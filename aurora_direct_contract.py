"""DE0 request/output contract only: no executor, lease, journal or activation.

Bindings must come from the operator/owner, never from model-supplied authority.
Paths below are lexical checks, not filesystem verification or a sandbox.
Future adapters must revalidate ordinary paths, revisions and ownership at use.
"""
from dataclasses import dataclass
import base64
import hashlib
import json
import math
from pathlib import PureWindowsPath
import re
import threading

from aurora_agent_manifest import _root, _unique_object, RESERVED_NAMES
from aurora_worker_admission import identifier

BINDING_SCHEMA = 'aurora.direct-binding.v1'
REQUEST_SCHEMA = 'aurora.direct-request.v1'
MAX_WIRE_BYTES = 65536
OPERATIONS = {'read_file', 'write_file', 'run_process'}
CORRELATION = ('agent_id', 'project_id', 'workspace_id', 'environment_id', 'epoch', 'binding_id')
DIGEST = re.compile(r'[0-9a-f]{64}\Z')
ENVIRONMENT_KEY = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,63}\Z')


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(',', ':')).encode('ascii')


def _parse(raw):
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_WIRE_BYTES:
        raise ValueError('Expected bounded UTF-8 JSON bytes, at most 64 KiB.')
    def invalid_constant(_):
        raise ValueError('Non-finite JSON numbers are unsupported.')
    try:
        value = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_unique_object,
                           parse_constant=invalid_constant)
        if type(value) is not dict:
            raise ValueError('Expected an object.')
        if len(_canonical(value)) > MAX_WIRE_BYTES:
            raise ValueError('Canonical request exceeds 64 KiB.')
        return value
    except (UnicodeError, RecursionError) as error:
        raise ValueError('Invalid bounded JSON text.') from error


def _fields(value, fields):
    if type(value) is not dict or value.keys() != set(fields):
        raise ValueError('Unknown or missing contract fields.')


def _integer(value, low, high, field):
    if type(value) is not int or not low <= value <= high:
        raise ValueError('Invalid ' + field + ' bound.')
    return value


def _seconds(value):
    if type(value) not in (int, float) or not 0.05 <= value <= 300 or not math.isfinite(value):
        raise ValueError('Timeout must be finite, from 0.05 to 300 seconds.')
    return value


def _text(value, limit, *, empty=False, nul=False):
    if type(value) is not str or not empty and not value:
        raise ValueError('Expected text.')
    try:
        if len(value.encode('utf-8')) > limit or not nul and '\0' in value:
            raise ValueError('Text exceeds its byte bound or contains NUL.')
    except UnicodeError as error:
        raise ValueError('Text must be valid UTF-8.') from error
    return value


def _relative(value, *, cwd=False):
    """Ordinary workspace-relative spelling; no drive, stream or alias traversal."""
    _text(value, 1024)
    if cwd and value == '.':
        return ()
    path = PureWindowsPath(value)
    parts = re.split(r'[\\/]', value)
    if path.drive or path.root or len(parts) > 64 or any(
            not p or p in {'.', '..'} or p.endswith((' ', '.')) or RESERVED_NAMES.fullmatch(p)
            or any(ord(c) < 32 or c in ':<>"|?*~' for c in p) for p in parts):
        raise ValueError('Use an ordinary relative path within the selected workspace.')
    return tuple(parts)


def parse_direct_binding(raw):
    """Detached operator policy; omitted mode defaults off, without inspecting disk."""
    value = _parse(raw)
    value.setdefault('mode', 'off')
    optional = ('file_write_mode',) if 'file_write_mode' in value else ()
    _fields(value, ('schema', 'mode', *CORRELATION, 'revision', 'workspace_root',
                    'capabilities', 'executables', 'environment_keys', 'limits', *optional))
    if optional and value['file_write_mode'] not in ('create_only', 'in_place_with_backup'):
        raise ValueError('Choose create_only or explicit in_place_with_backup file writes.')
    # Do not insert a default field: legacy frozen envelopes/digests stay identical.
    if value['schema'] != BINDING_SCHEMA or value['mode'] not in ('off', 'explicit'):
        raise ValueError('Unsupported direct binding schema/mode.')
    for key in CORRELATION:
        identifier(value[key], key)
    _integer(value['revision'], 1, 2**53 - 1, 'binding revision')
    value['workspace_root'] = str(_root(value['workspace_root']))
    capabilities = value['capabilities']
    if (type(capabilities) is not list or len(capabilities) > 3
            or any(type(v) is not str or v not in OPERATIONS for v in capabilities)
            or len(set(capabilities)) != len(capabilities)):
        raise ValueError('Declare distinct supported capabilities.')
    value['capabilities'] = sorted(capabilities)
    executables = value['executables']
    if type(executables) is not list or len(executables) > 16:
        raise ValueError('Declare at most 16 explicit executable aliases.')
    seen = set()
    for item in executables:
        _fields(item, ('id', 'path'))
        identifier(item['id'], 'executable id')
        if item['id'] in seen:
            raise ValueError('Duplicate executable alias.')
        seen.add(item['id'])
        item['path'] = str(_root(item['path']))
    value['executables'] = sorted(executables, key=lambda item: item['id'])
    keys = value['environment_keys']
    if (type(keys) is not list or len(keys) > 32 or any(type(k) is not str or
            not ENVIRONMENT_KEY.fullmatch(k) for k in keys)
            or len({k.upper() for k in keys}) != len(keys)):
        raise ValueError('Declare distinct environment key names; values are not inherited.')
    value['environment_keys'] = sorted(k.upper() for k in keys)
    limits = value['limits']
    _fields(limits, ('max_read_bytes', 'max_write_bytes', 'max_output_bytes', 'timeout_seconds'))
    for key, high in (('max_read_bytes', 4194304), ('max_write_bytes', 32768), ('max_output_bytes', 1048576)):
        _integer(limits[key], 1, high, key)
    _seconds(limits['timeout_seconds'])
    return value


@dataclass(frozen=True)
class PreparedDirectRequest:
    """Immutable intent for shared admission; never a dispatched or authorized job."""
    wire: bytes

    def admission_text(self):
        """Hash this complete frozen envelope in the existing admission authority."""
        return self.wire.decode('ascii')

    def review(self):
        """Bounded metadata only: do not expose argv, stdin, content or env values."""
        value = json.loads(self.wire)
        request, binding = value['request'], value['binding']
        return dict(schema='aurora.direct-review.v1', request_id=request['request_id'],
                    job_id=request['job_id'], operation=request['operation'],
                    correlation={k: request[k] for k in CORRELATION}, binding_revision=binding['revision'],
                    workspace_root=binding['workspace_root'], target=value['target'],
                    executable_id=request['payload'].get('executable_id'),
                    intent_sha256=hashlib.sha256(self.wire).hexdigest(),
                    filesystem_verified=False, ownership_acquired=False, dispatched=False,
                    requires_use_time_validation=True, native_input_fallback=False)


def prepare_direct_request(raw, *, binding_raw):
    """Validate/freeze one intent against supplied policy, with no I/O or dispatch."""
    binding = parse_direct_binding(binding_raw)
    request = _parse(raw)
    _fields(request, ('schema', 'request_id', 'job_id', *CORRELATION, 'binding_revision', 'operation', 'payload'))
    if request['schema'] != REQUEST_SCHEMA or binding['mode'] != 'explicit':
        raise ValueError('Direct execution is off or the request schema is unsupported.')
    for key in (*CORRELATION, 'request_id', 'job_id'):
        identifier(request[key], key)
    if any(request[k] != binding[k] for k in CORRELATION):
        raise ValueError('Request does not match selected workspace/owner/environment.')
    _integer(request['binding_revision'], 1, 2**53 - 1, 'binding revision')
    if request['binding_revision'] != binding['revision']:
        raise ValueError('Stale binding revision; review current policy.')
    operation, payload = request['operation'], request['payload']
    if type(operation) is not str or operation not in binding['capabilities']:
        raise ValueError('Requested capability is not enabled in the selected binding.')
    limits = binding['limits']
    root = _root(binding['workspace_root'])
    if operation in ('read_file', 'write_file'):
        fields = ('path', 'expected_sha256', 'offset', 'limit') if operation == 'read_file' else ('path', 'expected_sha256', 'text')
        _fields(payload, fields)
        target = str(root.joinpath(*_relative(payload['path'])))
        digest = payload['expected_sha256']
        if not (type(digest) is str and (DIGEST.fullmatch(digest) or operation == 'write_file' and digest == 'absent')):
            raise ValueError('Use an exact SHA-256 revision; absent is only for explicit file creation.')
        if operation == 'read_file':
            _integer(payload['offset'], 0, 2**53 - 1, 'offset')
            _integer(payload['limit'], 1, limits['max_read_bytes'], 'read bytes')
        else:
            _text(payload['text'], limits['max_write_bytes'], empty=True, nul=True)
    else:
        _fields(payload, ('executable_id', 'argv', 'cwd', 'environment', 'stdin_text', 'timeout_seconds', 'max_output_bytes'))
        identifier(payload['executable_id'], 'executable id')
        if payload['executable_id'] not in {item['id'] for item in binding['executables']}:
            raise ValueError('Executable must be selected by explicit operator alias; no PATH lookup.')
        target = str(root.joinpath(*_relative(payload['cwd'], cwd=True)))
        argv = payload['argv']
        if type(argv) is not list or len(argv) > 64:
            raise ValueError('Use at most 64 literal arguments; no shell command string.')
        for argument in argv:
            _text(argument, 4096, empty=True)
        environment = payload['environment']
        if type(environment) is not dict or len(environment) > 32:
            raise ValueError('Environment must be an explicit bounded mapping.')
        seen = set()
        for key, val in environment.items():
            if key.upper() not in binding['environment_keys'] or key.upper() in seen:
                raise ValueError('Environment key is not allowed or aliases another key.')
            seen.add(key.upper())
            _text(val, 4096, empty=True)
        payload['environment'] = {k.upper(): v for k, v in environment.items()}
        _text(payload['stdin_text'], 8192, empty=True, nul=True)
        if _seconds(payload['timeout_seconds']) > limits['timeout_seconds']:
            raise ValueError('Timeout exceeds operator policy.')
        _integer(payload['max_output_bytes'], 1, limits['max_output_bytes'], 'output bytes')
    wire = _canonical(dict(schema='aurora.direct-intent.v1', binding=binding, request=request, target=target))
    if len(wire) > MAX_WIRE_BYTES:
        raise ValueError('Combined binding/request exceeds the intent byte bound.')
    return PreparedDirectRequest(wire)


class DirectOutputBudget:
    """Shared stdout/stderr prefix budget; no reader/thread/process is started.

    Digests cover observed bytes only. EOF, process exit and side effects are
    separate evidence; a bounded prefix never claims complete process output.
    """
    def __init__(self, limit):
        self._limit = _integer(limit, 1, 1048576, 'output bytes')
        self._lock = threading.Lock()
        self._prefix = {name: bytearray() for name in ('stdout', 'stderr')}
        self._seen = dict(stdout=0, stderr=0)
        self._hash = {name: hashlib.sha256() for name in self._seen}

    @property
    def limit(self):
        return self._limit

    def feed(self, stream, chunk):
        if type(stream) is not str or stream not in self._prefix or type(chunk) is not bytes or len(chunk) > 65536:
            raise ValueError('Supply stdout/stderr bytes in chunks of at most 64 KiB.')
        with self._lock:
            remaining = self.limit - sum(len(v) for v in self._prefix.values())
            self._prefix[stream].extend(chunk[:remaining])
            self._seen[stream] += len(chunk)
            self._hash[stream].update(chunk)

    def snapshot(self):
        with self._lock:
            return dict(schema='aurora.direct-output.v1', limit=self.limit, complete=False,
                        streams={name: dict(observed_bytes=self._seen[name], retained_bytes=len(prefix),
                            omitted_bytes=self._seen[name] - len(prefix), observed_sha256=self._hash[name].hexdigest(),
                            prefix_base64=base64.b64encode(prefix).decode('ascii')) for name, prefix in self._prefix.items()})
