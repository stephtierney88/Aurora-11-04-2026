"""Explicit own-Chat reader admission contracts; no reads, tools or model calls.

Only trusted operator plumbing may select this separate enqueue parameter. Model
text, references and settings plans are never parsed for policy. Runtime budget
consumption and tool-result lifecycle belong to the later reader executor.
"""
from copy import deepcopy
import hashlib

from aurora_execution_history import canonical
from aurora_input_recovery import identity_key

POLICY_SCHEMA = 'aurora.chat-reader-policy.v1'
TASK_SCHEMA = 'aurora.chat-reader-task.v1'
BINDING_SCHEMA = 'aurora.chat-reader-attempt.v1'
PROFILE = 'own_chat_history'
OPERATIONS = ('history_page', 'read_original')
LIMITS = dict(metadata_events=30, excerpt_chars=2048, tool_calls=4,
              model_requests=3, deadline_seconds=120, result_bytes=32*1024)


def history_reader_policy(*, limits=None):
    """Build an explicit operator policy, optionally lowering any fixed upper cap.

    Deadline starts with execution, not queue admission. result_bytes measures
    aggregate UTF-8 encoded emitted results, not tokens or source characters.
    """
    if limits is None:limits={}
    if type(limits) is not dict or not set(limits)<=set(LIMITS):
        raise ValueError('Unknown reader limit; no additional capabilities allowed.')
    selected=dict(LIMITS,**limits)
    for key,value in selected.items():
        if type(value) is not int or not 1<=value<=LIMITS[key]:
            raise ValueError('Reader limit must be an integer in1..'+str(LIMITS[key])+': '+key)
    return dict(schema=POLICY_SCHEMA,profile=PROFILE,operations=list(OPERATIONS),limits=selected)


def checked_reader_policy(value):
    """Validate a complete policy without filling missing serialized fields."""
    if (type(value) is not dict or set(value)!={'schema','profile','operations','limits'}
            or type(value['limits']) is not dict or set(value['limits'])!=set(LIMITS)):
        raise ValueError('Expected an exact explicit reader policy.')
    expected=history_reader_policy(limits=value['limits'])
    if canonical(value)!=canonical(expected):raise ValueError('Unsupported reader policy/profile/operations.')
    return expected


def reader_task(scope, identity, policy):
    """Stable task identity for one original Chat input; retries retain this ID."""
    policy=checked_reader_policy(policy)
    task_id='reader-'+hashlib.sha256(canonical([TASK_SCHEMA,scope,identity_key(identity)])).hexdigest()
    return dict(schema=TASK_SCHEMA,task_id=task_id,policy=policy,
                policy_source='explicit_enqueue_parameter',
                policy_sha256=hashlib.sha256(canonical(policy)).hexdigest())


def checked_reader_task(value, scope, identity, plan):
    """Check scope/content binding and refuse unsupported transport before claim."""
    if type(value) is not dict or set(value)!={'schema','task_id','policy','policy_source','policy_sha256'}:
        raise ValueError('Invalid reader task fields.')
    expected=reader_task(scope,identity,value['policy'])
    if canonical(value)!=canonical(expected):raise ValueError('Reader task identity or policy digest differs.')
    if plan['effective'].get('model.transport',{}).get('value')!='chat_completions':
        raise ValueError('Reader policy requires explicit Chat Completions; no Responses downgrade or fallback.')
    return expected


def reader_attempt(scope, value, row, owner_epoch):
    """Describe the exact existing recovery attempt; this is not an execution grant.

    The recovery epoch binds the live catalog-owned channel. Old snapshots remain
    historical evidence after reopen; input and task identity do not change.
    """
    task=value['reader_task']
    return dict(schema=BINDING_SCHEMA,scope=deepcopy(scope),task_id=task['task_id'],
                policy_sha256=task['policy_sha256'],entry_id=identity_key(row['original_identity']),
                original_identity=deepcopy(row['original_identity']),identity=deepcopy(row['identity']),
                attempt=row['attempt'],owner_epoch=owner_epoch)
