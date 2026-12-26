"""MC4a offline environment contract. No native input or provider access.

This lab is deliberately separate from runtime command admission. Only the fixed
counter/text surfaces are supported; external effects must use the shared authority.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import uuid


def utc_now():
    return datetime.now(timezone.utc).isoformat()


class EnvironmentSession:
    """One environment, one input owner, one boot epoch, bounded receipt history."""

    def __init__(self, environment_id, *, receipt_limit=2048, backend=None):
        if not isinstance(environment_id, str) or not 1 <= len(environment_id) <= 80:
            raise ValueError('Invalid environment identity')
        self.environment_id = environment_id
        self.epoch = uuid.uuid4().hex
        self.owner = 'agent'
        self.lease = 1
        self.revision = 0
        self.counter = 0
        self.text = 'Private synthetic surface — no application is connected.'
        self.stopped = False
        self.receipts = {}
        self.receipt_limit = receipt_limit
        self.backend = backend
        self.observation = {}
        self._observe()

    def _observe(self):
        if self.backend is not None:
            observation = self.backend.observe()
            self.counter, self.text = observation['counter'], observation['text']
            self.observation = observation
        self.revision += 1
        self.frame_id = f'{self.epoch}:{self.revision}'
        self.observed_at = utc_now()

    def snapshot(self):
        return dict(environment_id=self.environment_id, epoch=self.epoch,
                    kind=self.backend.kind if self.backend else 'synthetic', owner=self.owner, lease=self.lease,
                    stopped=self.stopped, frame_id=self.frame_id,
                    observed_at=self.observed_at, counter=self.counter, text=self.text,
                    held_inputs=[], billing='none', capabilities=['increment', 'set_text'],
                    **deepcopy({k:v for k,v in self.observation.items() if k not in {'counter','text'}}))

    def _stop(self):
        self.stopped = True
        self.owner = 'none'
        self.lease += 1
        if self.backend is None:
            self._observe()

    def handle(self, request):
        """Validate exact identity before effects; never infer or replay actions."""
        before = self.snapshot()
        request_id = request.get('request_id') if isinstance(request, dict) else None
        base = dict(request_id=request_id, recorded_at=utc_now(), duplicate=False)
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 100:
            return dict(base, status='rejected', reason='invalid_request_id', state=before)
        try:
            wire = json.dumps(request, sort_keys=True, allow_nan=False)
        except (TypeError, ValueError):
            return dict(base, status='rejected', reason='invalid_payload', state=before)
        if len(wire) > 4096:
            return dict(base, status='rejected', reason='request_too_large', state=before)
        digest = hashlib.sha256(wire.encode('utf-8')).hexdigest()
        if request_id in self.receipts:
            old_digest, receipt = self.receipts[request_id]
            if old_digest != digest:
                return dict(base, status='rejected', reason='identity_conflict', state=before)
            # The state in this receipt is historical, not a fresh Watch.
            result = deepcopy(receipt)
            result['duplicate'] = True
            return result
        if len(self.receipts) >= self.receipt_limit:
            if not self.stopped:
                self._stop()
            return dict(base, status='rejected', reason='receipt_capacity_stop', state=self.snapshot())
        try:
            allowed = {'request_id', 'environment_id', 'epoch', 'op', 'actor', 'lease', 'frame_id', 'payload', 'target_id'}
            if set(request) - allowed:
                raise ValueError('unsupported_fields')
            if request.get('environment_id') != self.environment_id:
                raise ValueError('wrong_environment')
            if request.get('epoch') != self.epoch:
                raise ValueError('stale_epoch')
            op = request.get('op')
            if self.stopped and op != 'watch':
                raise ValueError('stopped')
            if not isinstance(op, str) or op not in {'watch', 'take_control', 'release', 'act', 'stop'}:
                raise ValueError('unsupported_operation')
            if op != 'watch':
                if type(request.get('lease')) is not int or request['lease'] != self.lease:
                    raise ValueError('stale_lease')
                actor = request.get('actor')
                if not isinstance(actor, str) or actor not in {'human', 'agent'}:
                    raise ValueError('invalid_actor')
                if op in {'take_control', 'release', 'stop'} and actor != 'human':
                    raise ValueError('human_control_required')
            if op != 'act' and request.get('payload') not in (None, {}):
                raise ValueError('unexpected_payload')
            if op == 'take_control':
                if self.owner != 'agent':
                    raise ValueError('already_human_owned')
                self.owner = 'human'
                self.lease += 1
                self._observe()
            elif op == 'release':
                if self.owner != 'human':
                    raise ValueError('human_ownership_required')
                self.owner = 'agent'
                self.lease += 1
                # Resume has a new observation; no old action is automatically run.
                self._observe()
            elif op == 'stop':
                self._stop()
            elif op == 'act':
                if actor != self.owner:
                    raise ValueError('not_input_owner')
                if request.get('frame_id') != self.frame_id:
                    raise ValueError('stale_frame')
                if self.backend and request.get('target_id') != self.observation['target_id']:
                    raise ValueError('wrong_target')
                payload = request.get('payload')
                if not isinstance(payload, dict):
                    raise ValueError('invalid_action')
                if payload == {'action': 'increment'}:
                    if self.counter >= 10000:
                        raise ValueError('counter_limit')
                    if self.backend:
                        self.backend.act('increment')
                    else:
                        self.counter += 1
                elif set(payload) == {'action', 'text'} and payload['action'] == 'set_text':
                    if not isinstance(payload['text'], str) or len(payload['text']) > 240:
                        raise ValueError('text_limit')
                    if self.backend:
                        self.backend.act('set_text', payload['text'])
                    else:
                        self.text = payload['text']
                else:
                    raise ValueError('unsupported_action')
                self._observe()
            elif op == 'watch' and self.backend and not self.stopped:
                self._observe()
            receipt = dict(base, status='observed' if op == 'watch' else 'applied',
                           reason=op, before=before, state=self.snapshot())
        except ValueError as error:
            receipt = dict(base, status='rejected', reason=str(error), state=self.snapshot())
        except Exception:
            # A browser action may have landed before observation/ack failed.
            # Close this epoch rather than implying no effect or retrying it.
            if self.backend is None:
                raise
            self._stop()
            receipt = dict(base, status='failed_uncertain', reason='browser_failure_no_retry', state=self.snapshot())
        self.receipts[request_id] = digest, deepcopy(receipt)
        return receipt
