"""One-task overload recovery evidence. No I/O, replay, model calls or own locks.

TaskContinuation owns this state under its lock. Runtime separately proves live
gates, cancellation generations, route stability and freshly acquired pixels.
"""
import copy
import uuid

from aurora_provider_failures import failure_from_wire

PENDING = {'waiting', 'observation_needed', 'waiting_capture', 'ready'}


def capture_target(frame):
    geometry = (frame or {}).get('geometry') or {}
    target = geometry.get('target') or {}
    if geometry.get('status') != 'bracketed':
        return None
    kind = target.get('kind')
    if kind not in {'foreground', 'foreground_client', 'primary', 'virtual'}:
        return None
    hwnd, pid = target.get('hwnd'), target.get('pid')
    if type(hwnd) is not int or type(pid) is not int or (kind in {'foreground', 'foreground_client'} and (hwnd <= 0 or pid <= 0)):
        return None
    return dict(kind=kind, hwnd=hwnd, pid=pid)


class ProviderRecovery:
    delay_seconds = 5.0
    observation_seconds = 15.0

    def __init__(self):
        self.state, self.reason, self.used = 'idle', '', False
        self.ticket, self.plan, self.boundary = {}, {}, {}
        self.target = None
        self.due_at = self.expires_at = 0.0
        self.capture_generation = 0
        self.frame_id = self.recovery_request_id = ''
        self.observation = ''

    def arm(self, *, task_id, request, failure, plan, generations, observation, frame, now, deadline):
        classified = failure_from_wire(failure)
        if (self.used or not classified or not classified.overload_candidate or not request.get('request_started')
                or request.get('phase') != 'failed' or not request.get('inference_request_id')):
            return False
        if (plan.get('configured_auth') not in {'api_key', 'openai_chatgpt'}
                or plan.get('configured_transport') != 'chat_completions'
                or not plan.get('model_name') or request.get('requested_model') != plan['model_name']):
            return False
        expected = 'chatgpt_subscription' if plan['configured_auth'] == 'openai_chatgpt' else 'api_http'
        if classified.transport != expected:
            return False
        target = capture_target(frame)
        if observation not in {'visual', 'readback'} or (observation == 'visual' and
                (not target or (frame or {}).get('provenance', {}).get('status') != 'acquired')):
            return False
        if deadline <= now + self.delay_seconds:
            return False
        self.used, self.state, self.reason = True, 'waiting', 'server_is_overloaded'
        self.ticket = dict(ticket_id='recovery-' + uuid.uuid4().hex, task_id=task_id,
                           failed_request_id=request['inference_request_id'], **generations)
        self.plan, self.target = copy.deepcopy(plan), target
        self.observation = observation
        self.due_at = now + self.delay_seconds
        self.expires_at = min(deadline, self.due_at + self.observation_seconds)
        return True

    def status(self, now):
        state = self.state
        if state == 'waiting' and now >= self.due_at:
            state = 'observation_needed' if self.observation == 'visual' else 'ready'
        return dict(state=state, reason=self.reason, used=self.used, limit=1,
                    remaining_attempts=0 if self.used else 1,
                    delay_seconds=self.delay_seconds, remaining_seconds=round(max(0, self.due_at-now), 3),
                    expired=bool(self.used and now >= self.expires_at), observation=self.observation,
                    ticket=copy.deepcopy(self.ticket), capture_request_generation=self.capture_generation,
                    frame_id=self.frame_id, recovery_request_id=self.recovery_request_id,
                    model=self.plan.get('model_name', ''), reasoning_effort=self.plan.get('reasoning_effort'))

    def abort(self, reason):
        if self.state in PENDING or self.state == 'reserved':
            self.state, self.reason = 'stopped', reason

    def bind_capture(self, ticket, generation, boundary, now):
        if ticket != self.ticket or self.status(now)['state'] != 'observation_needed' or now >= self.expires_at:
            return False
        self.capture_generation, self.boundary = generation, copy.deepcopy(boundary)
        self.state = 'waiting_capture'
        return True

    def accept_frame(self, ticket, frame, *, fresh, now):
        stamp = (frame or {}).get('provenance') or {}
        if (ticket != self.ticket or self.state != 'waiting_capture' or now >= self.expires_at or not fresh
                or stamp.get('request_generation') != self.capture_generation or not stamp.get('frame_id')
                or capture_target(frame) != self.target):
            return False
        self.frame_id, self.state = stamp['frame_id'], 'ready'
        return True

    def reserve(self, ticket, now):
        if ticket != self.ticket or self.status(now)['state'] != 'ready' or now >= self.expires_at:
            return False
        self.state = 'reserved'
        return True
