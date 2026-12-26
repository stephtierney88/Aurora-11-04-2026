"""Explicit selective publication wire contract; no private admission or storage."""
from __future__ import annotations

import re

from aurora_horizon_draft_commands import parse_draft_arguments, encode_preservation_draft_command

COMMAND = 'APPLY_HORIZON_REFRESH'
SIGNATURE = COMMAND + '(selection_json_base64url, draft_digest)'
SUMMARY = ('Explicitly publish complete Horizon choices against the exact fresh draft. '
    'Retained identities/links survive; included hierarchy rows get new IDs. '
    'No automatic synchronization or save; legacy/global preserve defaults remain unchanged.')


def parse_publication_arguments(args):
    """Strict manifest/digest validation before any command in a batch dispatches."""
    if (not isinstance(args, (list, tuple)) or len(args) != 2
            or any(not isinstance(arg, str) for arg in args)
            or not re.fullmatch(r'[0-9a-f]{64}', args[1])):
        raise ValueError(SIGNATURE + '; use the full digest from DRAFT_HORIZON_REFRESH.')
    options = parse_draft_arguments([args[0]])
    return {'selection': options['selection'], 'expected_draft_digest': args[1]}


def encode_preservation_publication_command(selection, draft_digest):
    """Frame only identity/index choices; never interpolate plan text or file paths."""
    token = encode_preservation_draft_command(selection).split('(', 1)[1].split(',', 1)[0]
    parse_publication_arguments([token, draft_digest])
    return f'{COMMAND}({token},{draft_digest})'


def publication_contract():
    return dict(parameter_validation='pre_dispatch', argument_style='positional', min_arguments=2, max_arguments=2,
        parameters=[dict(name='selection_json_base64url', type='string', required=True),
                    dict(name='draft_digest', type='string', required=True)],
        effects=SUMMARY, semantics=SUMMARY + ' This is an explicit memory mutation, including in preserve mode. '
            'Preview complete current/incoming rows, choose every row and acknowledge exact disclosed reasons, '
            'then build DRAFT_HORIZON_REFRESH and use its digest. The runtime rebuilds under settings then GOAL locks. '
            'No implicit identity repair. Use SHOW_HORIZON_ENTRIES explicitly if needed and refresh selections. '
            'All-retain/all-omit is unchanged; equal-text remove/include creates new identity. '
            'SAVE_TASKS remains separate; GUI Apply and automatic selective refresh are not supplied by this command.',
        result=dict(protocol='aurora_memory_command_result_v1', receipt_field='memory_command_results',
            failure_policy='Malformed/stale/cancelled requests fail before effects and stop the batch tail. '
                'Unexpected publication/restoration failures report failed_uncertain, never automatic retry. '
                'External exact duplicates use shared admission and original receipts; changed payloads conflict.'))
