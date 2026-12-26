"""Bounded message-route intent; no credentials, settings store or provider access.

This records a selected billing route, not connection readiness, model support or
permission to execute. Missing intent preserves the existing runtime-default path.
"""
from copy import deepcopy
import hashlib
import json

ROUTE_SCHEMA = 'aurora.message-route.v1'
ROUTE_MODES = frozenset({'api_key', 'openai_chatgpt'})
ROUTE_SOURCES = frozenset({'message_override', 'runtime_default'})


class MessageRouteError(ValueError):
    """The selected message route is unavailable; never substitute another route."""


def validate_message_route_intent(value):
    """Return a detached canonical selection; reject unknown fields/route aliases."""
    if value is None:
        return None
    if (type(value) is not dict or set(value) != {'schema', 'mode', 'source', 'scope'}
            or value['schema'] != ROUTE_SCHEMA or value['scope'] != 'message'
            or type(value['mode']) is not str or value['mode'] not in ROUTE_MODES
            or type(value['source']) is not str or value['source'] not in ROUTE_SOURCES):
        raise ValueError('Select an exact API or Subscription message route with a supported source and scope.')
    return deepcopy(value)


def message_route_intent(mode, *, source='message_override'):
    """Freeze an already selected route. No implicit resolution of auto/inherit."""
    return validate_message_route_intent(dict(schema=ROUTE_SCHEMA, mode=mode, source=source, scope='message'))


def message_route_digest(value):
    """Empty identifies legacy absence; routed selections use a separate digest."""
    route = validate_message_route_intent(value)
    if route is None:
        return ''
    raw = json.dumps(route, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def take_compatible_input_batch(input_queue):
    """Take one FIFO prefix without combining distinct route intents.

    Matches Queue.get bookkeeping: removal never acknowledges unfinished tasks.
    Validate the selected prefix before removing anything; legacy strings coalesce.
    """
    with input_queue.not_empty:
        if not input_queue.queue:
            return []
        route = validate_message_route_intent(getattr(input_queue.queue[0], 'route_intent', None))
        count = 0
        for value in input_queue.queue:
            selected = validate_message_route_intent(getattr(value, 'route_intent', None))
            if selected != route:
                break
            count += 1
        values = [input_queue.queue.popleft() for _ in range(count)]
        input_queue.not_full.notify_all()
        return values
