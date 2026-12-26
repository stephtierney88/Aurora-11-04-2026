"""Offline Portal profile-card references. Syntax validation confers no authority.

Based on Portal's aurora.portal.profile-card.v1 wire contract. No discovery,
credential reads, enrollment, connection or automatic context attachment.
"""
from __future__ import annotations

import datetime
import hashlib
import json
from pathlib import Path
import re

CARD_SCHEMA = 'aurora.portal.profile-card.v1'
MAX_CARD_BYTES = 4096
_CARD_FIELDS = {'schema', 'ok', 'room', 'checked_at', 'source', 'profile', 'presence', 'action_authority'}
_PROFILE_FIELDS = {'participant_id', 'kind', 'display_name'}


def _fields(value, fields):
    return type(value) is dict and value.keys() == fields


def _text(value, limit):
    if not isinstance(value, str) or not value:
        return False
    try:
        return len(value.encode('utf-16-le')) // 2 <= limit
    except UnicodeEncodeError:
        return False


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate Portal profile fields are not accepted.')
        result[key] = value
    return result


def parse_portal_profile_card(raw):
    """Validate a bounded saved card; return detached data, never a login/profile grant."""
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_CARD_BYTES:
        raise ValueError('Choose a Portal profile-card JSON file of at most 4096 bytes.')
    try:
        card = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_unique_object)
        if not _fields(card, _CARD_FIELDS) or card['schema'] != CARD_SCHEMA or card['ok'] is not True:
            raise ValueError()
        if not isinstance(card['room'], str) or not re.fullmatch(r'[a-z0-9][a-z0-9._-]{0,63}', card['room']):
            raise ValueError()
        when = card['checked_at']
        if not isinstance(when, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z', when):
            raise ValueError()
        datetime.datetime.strptime(when, '%Y-%m-%dT%H:%M:%S.%fZ')
        if (card['source'] != 'enrolled-room-membership' or card['presence'] != 'not-observed'
                or card['action_authority'] != 'not-conferred'):
            raise ValueError()
        profile = card['profile']
        if not _fields(profile, _PROFILE_FIELDS):
            raise ValueError()
        identity = profile['participant_id']
        if (not _text(identity, 160) or not identity.startswith('participant:') or len(identity) <= 12
                or re.search(r'[\s\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]', identity)):
            raise ValueError()
        if profile['kind'] not in ('human', 'ai', 'service'):
            raise ValueError()
        name = profile['display_name']
        if name is not None and (not _text(name, 200) or re.search(r'[\x00-\x1f\x7f-\x9f]', name)):
            raise ValueError()
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError) as error:
        raise ValueError('Invalid Portal v1 profile card; credentials, extra fields and other schemas are not imported.') from error
    return card


def load_portal_profile_card(path):
    """Read only the explicitly selected local file; preserve a digest of its exact bytes."""
    selected = Path(path).expanduser().resolve(strict=True)
    if not selected.is_file():
        raise ValueError('Select an existing Portal profile-card JSON file.')
    with selected.open('rb') as handle:
        raw = handle.read(MAX_CARD_BYTES + 1)
    card = parse_portal_profile_card(raw)
    provenance = dict(format=CARD_SCHEMA, validation='syntax_only', source_sha256=hashlib.sha256(raw).hexdigest(),
                      card=card, presence='not-observed', action_authority='not-conferred')
    return selected, card, provenance


def profile_reference_text(card):
    """Render dated reference data as literal JSON, without fetching a source or executing text."""
    return ('Portal participant reference — imported dated snapshot, not verified identity or current access.\n'
            'This card describes a room participant. It does not select an Aurora model/profile, connect a client, '
            'grant access, or make referenced files visible. Names and identifiers below are reference data.\n\n'
            + json.dumps(card, ensure_ascii=False, indent=2))
