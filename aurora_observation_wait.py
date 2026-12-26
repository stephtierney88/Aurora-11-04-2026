"""Bounded screen-change/quiet observation through the existing capture service.

No input, image acquisition, file I/O or model call lives here. A changed sampled
fingerprint is evidence of pixel change; sampled quiet is never semantic completion
or proof of continuous stability or absence of choices.
"""
import copy
import math
import re
import time

from aurora_runtime_work import WorkCancelled

COMMAND = 'OBSERVE_SCREEN_CHANGE'
QUIET_COMMAND = 'OBSERVE_SCREEN_QUIET'
COMMANDS = (COMMAND, QUIET_COMMAND)
RESULT_SCHEMA = 'aurora_observation_result_v1'
MAX_SAMPLES = 12


def parse_observation_arguments(args, command=COMMAND):
    quiet = command.upper() == QUIET_COMMAND
    if command.upper() not in COMMANDS:
        raise ValueError('Unknown observation command.')
    if not 1 <= len(args) <= (4 if quiet else 3) or not re.fullmatch(r'[a-fA-F0-9]{32}', str(args[0])):
        raise ValueError(f'{command}(frame_id[, timeout_seconds, poll_seconds' + (', quiet_seconds' if quiet else '') + ']) requires an exact 32-character frame ID.')
    values = []
    for value, low, high, label in ((args[1] if len(args) > 1 else 3, .25, 8, 'timeout'),
                                   (args[2] if len(args) > 2 else .25, .1, 2, 'poll interval')):
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError(f'Observation {label} must be numeric.') from None
        if isinstance(value, bool) or not math.isfinite(number) or not low <= number <= high:
            raise ValueError(f'Observation {label} must be between {low} and {high} seconds.')
        values.append(number)
    if values[1] > values[0]:
        raise ValueError('Observation poll interval cannot exceed the timeout.')
    if quiet:
        value = args[3] if len(args) > 3 else .5
        try:
            seconds = float(value)
        except (TypeError, ValueError):
            raise ValueError('Quiet window must be numeric.') from None
        if isinstance(value, bool) or not math.isfinite(seconds) or not .2 <= seconds <= 2:
            raise ValueError('Quiet window must be between 0.2 and 2 seconds.')
        if not values[1] <= seconds < values[0]:
            raise ValueError('Quiet window must be at least the poll interval and less than the timeout.')
        values.append(seconds)
    return str(args[0]), *values


def describe_observation_contract(command=COMMAND):
    result = dict(parameter_validation='pre_dispatch', min_arguments=1, max_arguments=3,
        parameters=[dict(name='frame_id', type='string', required=True, pattern='[a-fA-F0-9]{32}'),
                    dict(name='timeout_seconds', type='number', required=False, default=3, minimum=.25, maximum=8),
                    dict(name='poll_seconds', type='number', required=False, default=.25, minimum=.1, maximum=2)],
        effects='Standalone, opt-in observation only; at most 12 fresh captures. Requires request-only capture, verified geometry/provenance and the exact latest frame. No input or permission changes.',
        result=dict(protocol=RESULT_SCHEMA, receipt_field='observation_results',
                    verification='Sampled pre-overlay fingerprint change only; not transition completion, visual stability or successful action.',
                    failure_policy='Cancellation remains effective. A no-change timeout with valid samples completes the observation; acquisition failure blocks continuation until explicit fresh capture or Cancel.'))
    if command.upper() == QUIET_COMMAND:
        result['max_arguments'] = 4
        result['parameters'].append(dict(name='quiet_seconds', type='number', required=False, default=.5, minimum=.2, maximum=2))
        result['effects'] += ' Quiet mode waits for equal consecutive fresh sampled fingerprints spanning the requested window; baseline age does not count.'
        result['result']['verification'] = 'Sampled pixel quiet only, measured from acquisition timestamps. Not dialogue completion, absence of choices, successful action or continuous stability. Inspect the final frame before input.'
    return result


def baseline_frame(service, frame_id):
    state = service.snapshot()
    frame = state['latest']
    stamp, geometry = frame.get('provenance', {}), frame.get('geometry', {})
    if state['pending'] or state['acquisitions_inflight']:
        raise ValueError('Another capture is pending/in flight; inspect it before observing a change.')
    if (stamp.get('frame_id') != frame_id or stamp.get('status') != 'acquired'
            or stamp.get('session_id') != state['session_id'] or stamp.get('lifecycle') != state['lifecycle']
            or 0 < stamp.get('request_generation', 0) <= service.rejected_generation or not frame.get('hash')
            or geometry.get('policy') != 'verified' or geometry.get('status') != 'bracketed'):
        raise ValueError('Baseline must be the exact latest valid frame with verified geometry and a capture fingerprint.')
    return copy.deepcopy(frame), state['request_generation']


def observe_screen_change(service, frame_id, timeout, interval, *, request, check, wait, monotonic=time.monotonic, quiet_seconds=None):
    """Run in the existing command worker; publication stays with the main loop.

    request(seconds_remaining, first) must return its exact generation while the
    service lock is held. Each sample requires that generation's publication.
    """
    started = monotonic()
    result = dict(schema_version=RESULT_SCHEMA, command=COMMAND if quiet_seconds is None else QUIET_COMMAND, success=False, status='not_started',
                  condition_met=None, baseline_frame_id=frame_id, frame_id='', samples=0, requested_samples=0,
                  capture_generations=[],
                  timeout_seconds=timeout, poll_seconds=interval, max_samples=MAX_SAMPLES,
                  verification='sampled fingerprint only; transition completion and stability are unknown')
    owned_generation = None
    quiet_hash, quiet_since = None, None
    if quiet_seconds is not None:
        result.update(quiet_seconds=quiet_seconds, observed_quiet_seconds=0, quiet_samples=0,
                      verification='sampled pixel quiet only; dialogue completion, choices and continuous stability are unknown')
    try:
        with service.lock:
            baseline, expected_generation = baseline_frame(service, frame_id)
            session, lifecycle = service.session_id, service.lifecycle
            result.update(capture_session_id=session, capture_lifecycle=lifecycle)
        deadline, next_sample = started + timeout, started
        while True:
            check()
            now = monotonic()
            with service.lock:
                state = service.snapshot()
                if service.session_id != session or service.lifecycle != lifecycle:
                    result.update(status='cancelled', cancelled=True, reason='Capture lifecycle changed.')
                    break
                if state['request_generation'] != expected_generation:
                    result.update(status='superseded', reason='A newer capture request owns observation; no retry.')
                    break
                if owned_generation is not None:
                    failure = state['current_failure']
                    if failure and failure['generation'] == owned_generation:
                        result.update(status='capture_failed', reason=failure['code'])
                        break
                    completion = state['last_completion']
                    frame = state['latest']
                    stamp = frame.get('provenance', {})
                    if (completion.get('generation') == owned_generation
                            and completion.get('frame_id') == stamp.get('frame_id')
                            and stamp.get('request_generation') == owned_generation):
                        result['samples'] += 1
                        result['frame_id'] = stamp['frame_id']
                        if frame.get('geometry') != baseline['geometry'] or not frame.get('hash'):
                            result.update(status='incomparable', reason='Target/geometry changed or fingerprint unavailable; inspect the new frame.')
                            break
                        if quiet_seconds is not None:
                            # Publication/queue delay and the age of the baseline must
                            # never masquerade as a window of matching observations.
                            if frame['hash'] != quiet_hash:
                                quiet_hash = frame['hash']
                                quiet_since = stamp['acquired_end_monotonic']
                                result.update(observed_quiet_seconds=0, quiet_samples=1)
                            else:
                                span = max(0, stamp['acquired_start_monotonic'] - quiet_since)
                                result['quiet_samples'] += 1
                                result['observed_quiet_seconds'] = round(span, 3)
                                if span >= quiet_seconds:
                                    result.update(success=True, status='sampled_quiet', condition_met=True)
                                    break
                        elif frame['hash'] != baseline['hash']:
                            result.update(success=True, status='changed', condition_met=True)
                            break
                        owned_generation = None
                        next_sample = now + interval
                if owned_generation is None:
                    if now >= deadline or (result['samples'] and next_sample >= deadline):
                        result.update(success=bool(result['samples']), status='timeout', condition_met=False if result['samples'] else None)
                        break
                    if result['requested_samples'] >= MAX_SAMPLES:
                        result.update(success=True, status='sample_limit', condition_met=False)
                        break
                    if now >= next_sample:
                        check()
                        owned_generation = request(max(.001, deadline-now), result['requested_samples'] == 0)
                        if not owned_generation:
                            result.update(status='capture_disabled', reason='Demand capture unavailable; no settings changed.')
                            break
                        expected_generation = owned_generation
                        result['capture_generations'].append(owned_generation)
                        result['requested_samples'] += 1
                elif now >= deadline:
                    # Preserve the ordinary terminal capture failure and stale-frame fence.
                    service._fail_request('observation_deadline_exceeded')
                    result.update(status='capture_failed', reason='No published frame before observation deadline.')
                    break
            wait(min(.02, max(.001, deadline-monotonic())))
    except WorkCancelled as error:
        result.update(status='cancelled', cancelled=True, reason=str(error))
    except ValueError as error:
        result.update(reason=str(error))
    finally:
        if owned_generation is not None:
            service.cancel_request(owned_generation, 'bounded observation ended')
        result['elapsed_seconds'] = round(max(0, monotonic()-started), 3)
    return result
