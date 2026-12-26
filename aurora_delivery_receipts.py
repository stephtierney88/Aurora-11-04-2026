"""Correlate an input's first model turn without changing its text or retry policy.

Receipts describe local preparation/request attempts and accepted responses, not
remote cancellation or successful tool execution. Historical re-inclusion is not
tracked here. No prompt text, credentials, or provider error bodies are logged.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
import hashlib
import json
import re
import uuid
from aurora_provider_failures import failure_snapshot
from aurora_message_routes import validate_message_route_intent


DELIVERY_SCHEMA = 1
IDENTITY_FIELDS = ("request_id", "message_id", "client_id")
TURN_PHASES = ("preparing", "prepared", "submitted", "responded", "failed", "cancelled", "not_sent")
TERMINAL_PHASES = frozenset({"responded", "failed", "cancelled", "not_sent"})
_current = ContextVar("aurora_input_delivery", default=None)

RESPONSE_ORIGIN_SCHEMA = 'aurora.response-origin.v1'


def validate_response_origin(value, *, bound=False):
    """Validate bounded identifiers only; this is correlation, not turn completion."""
    required = {'schema', 'inference_request_id', 'request_phase', 'request_started'}
    optional = {'task_id'}
    if bound:
        required.add('content_sha256')
    if not isinstance(value, dict) or set(value)-required-optional or not required<=set(value):
        raise ValueError('Unsupported response-origin fields.')
    if (value['schema'] != RESPONSE_ORIGIN_SCHEMA
            or not isinstance(value['inference_request_id'], str)
            or not re.fullmatch(r'turn-[0-9a-f]{32}', value['inference_request_id'])
            or value['request_phase'] not in ('submitted', 'responded')
            or type(value['request_started']) is not bool):
        raise ValueError('Invalid response-origin request identity or phase.')
    if 'task_id' in value and (not isinstance(value['task_id'], str)
            or not re.fullmatch(r'[A-Za-z0-9:_-]{1,160}', value['task_id'])):
        raise ValueError('Invalid response-origin task identity.')
    if bound and (not isinstance(value['content_sha256'], str)
            or not re.fullmatch(r'[0-9a-f]{64}', value['content_sha256'])):
        raise ValueError('Invalid response-origin content digest.')
    return deepcopy(value)


def response_content_digest(content):
    """Digest the exact appended content, including its stored timestamp prefix."""
    encoded = json.dumps(content, ensure_ascii=True, sort_keys=True,
                         separators=(',', ':'), allow_nan=False).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def bind_response_origin(entries, origin):
    """Bind explicitly supplied response origin; never infer origins from time/text."""
    if origin is None:
        return entries
    source = validate_response_origin(origin)
    result = deepcopy(entries)
    for row in result:
        if row.get('role') != 'assistant' or 'response_origin' in row:
            raise ValueError('Response origin requires a new assistant message.')
        row['response_origin'] = dict(source, content_sha256=response_content_digest(row.get('content')))
    return result


def response_origin_readback(row):
    """Show recorded origin and content agreement without asserting complete work."""
    if 'response_origin' not in row:
        return {'status': 'not_recorded', 'turn_completion': 'not_established'}
    try:
        origin = validate_response_origin(row['response_origin'], bound=True)
        matches = (response_content_digest(row['content']) == origin['content_sha256']
                   if 'content' in row else None)
    except (ValueError, TypeError, RecursionError, UnicodeError):
        return {'status': 'invalid_recorded_origin', 'turn_completion': 'not_established'}
    return dict(status='recorded', origin=origin, content_matches_recorded=matches,
                turn_completion='not_established',
                scope='Response/message correlation only; command admission, receipts and tool completion are separate.')


def input_identities(values):
    """Copy complete identities only; repeated text is never an identity."""
    result, seen = [], set()
    for value in values or ():
        if not isinstance(value, dict):
            continue
        identity = {key: value.get(key) for key in IDENTITY_FIELDS}
        if not all(isinstance(item, str) and item and len(item) <= 512 for item in identity.values()):
            continue
        key = tuple(identity.values())
        if key not in seen:
            seen.add(key)
            result.append(identity)
    return tuple(result)


class TrackedInput(str):
    """A legacy-compatible string carrying inbox identity through queue pickling."""
    def __new__(cls, text, identity=None, *, route_intent=None):
        value = super().__new__(cls, text)
        value.delivery_refs = input_identities([identity] if identity else ())
        route = validate_message_route_intent(route_intent)
        if route is not None:
            value.route_intent = route
        return value


def queued_input_identities(values):
    return input_identities(ref for value in values for ref in getattr(value, "delivery_refs", ()))


class TurnDelivery:
    def __init__(self, writer, references, *, observer=None, guard=None, route_intent=None):
        self.writer, self.references = writer, input_identities(references)
        self.inference_request_id = "turn-" + uuid.uuid4().hex
        self.phase, self.sequence, self.model = "", 0, ""
        self.request_started = False
        self.provider_failure = {}
        self.receipt_errors = 0
        self.observer, self.observer_errors = observer, 0
        self.guard = guard
        self.route_intent = validate_message_route_intent(route_intent)
        self.resolved_auth_mode = ''

    def response_origin(self):
        """Called only when a usable response is appended; preserve request identity."""
        if self.phase not in ('submitted', 'responded'):
            return None
        origin = dict(schema=RESPONSE_ORIGIN_SCHEMA, inference_request_id=self.inference_request_id,
                      request_phase=self.phase, request_started=self.request_started)
        if getattr(self, 'task_id', ''):
            origin['task_id'] = self.task_id
        return validate_response_origin(origin)

    def observe(self, phase):
        if self.observer is not None:
            try:
                self.observer(self, phase)
            except Exception:
                # Diagnostics must not lose input or trigger a retry.
                self.observer_errors += 1

    def emit(self, phase, *, reason="", model="", provider_model=""):
        if phase not in TURN_PHASES or self.phase in TERMINAL_PHASES:
            return
        if self.guard is not None:
            self.guard(self, phase)
        self.phase, self.sequence = phase, self.sequence + 1
        if model:
            self.model = str(model)
        if phase == "submitted":
            self.request_started = True
        self.observe(phase)
        for identity in self.references:
            try:
                self.writer("message_model_delivery", **identity,
                    delivery_schema=DELIVERY_SCHEMA, inference_request_id=self.inference_request_id,
                    sequence=self.sequence, phase=phase, requested_model=self.model,
                    provider_model=str(provider_model), request_started=self.request_started,
                    remote_cancellation_confirmed=False, reason=str(reason)[:500],
                    **({'route_intent': deepcopy(self.route_intent), 'resolved_auth_mode': self.resolved_auth_mode} if self.route_intent else {}),
                    **({'provider_failure': failure_snapshot(self.provider_failure)} if self.provider_failure else {}))
            except Exception:
                # Observability must not lose input, retry a request, or mask an
                # original error. The panel retains its last observed evidence.
                self.receipt_errors += 1


def current_delivery():
    return _current.get()


@contextmanager
def delivery_turn(writer, references, *, observer=None, guard=None, route_intent=None):
    delivery = TurnDelivery(writer, references, observer=observer, guard=guard, route_intent=route_intent)
    token = _current.set(delivery)
    try:
        delivery.emit("preparing", reason="Selected from input queue; waiting for turn preparation.")
        yield delivery
    finally:
        try:
            delivery.emit("failed", reason="Turn ended without a confirmed response. Inspect runtime details; no automatic resend.")
        finally:
            _current.reset(token)
