"""Read-only selective-preservation comparisons; never infer per-task identity."""
from __future__ import annotations

from collections import Counter
import copy
import hashlib
import json

from aurora_horizon_identity import HORIZON_FIELDS
from aurora_horizon_provenance import validate_provenance

PREVIEW_SCHEMA = 'aurora_horizon_refresh_preview_v1'
TEXT_PREVIEW_CHARS = 1000
PRESERVATION_REVIEW_SCHEMA = 'aurora_horizon_preservation_review_v1'
PRESERVATION_REASONS = {
    'retained_identity_unavailable': 'Retained rows lack aligned entry identities; do not create or guess them during preview.',
    'derived_source_unconfirmed': 'A derived writer has an unknown source or source version; do not assume it belongs to this refresh.',
    'explicit_correction_unmapped': 'An explicit correction has no per-task mapping to incoming plans; resolve its replacement scope explicitly.',
    'linked_derived_entries': 'Refreshing derived entries would discard explicit goal links; resolve those associations first.',
    'equal_text_overlap': 'Retained and incoming text overlaps; equality does not authorize merging, deduplication or ID reuse.',
    'cap_overflow': 'Keeping current candidates plus incoming plans exceeds the cap; choose explicitly rather than silently dropping entries.',
    'incoming_cap_omissions': 'The incoming projection is capped; review omitted coverage before accepting a replacement group.',
    'empty_incoming_group': 'Derived entries exist but the incoming group is empty; absence does not prove completion or authorize removal.',
}


def assess_horizon_preservation(current_rows, summary):
    """Explain conservative whole-group conflicts, without forming an executable merge."""
    derived = [row for row in current_rows if row['classification'] == 'derived']
    flags = {
        'retained_identity_unavailable': summary['keep_candidates'] > 0 and summary['metadata_status'] != 'aligned',
        'derived_source_unconfirmed': any(row['source_relation'] == 'unknown' for row in derived),
        'explicit_correction_unmapped': any(row['classification'] == 'explicit_correction' for row in current_rows),
        'linked_derived_entries': any(row['goal_uid'] is not None for row in derived),
        'equal_text_overlap': summary['equal_text_overlap_pairs'] > 0,
        'cap_overflow': summary['cap_overflow'] > 0,
        'incoming_cap_omissions': summary['incoming_omitted_by_cap'] > 0,
        'empty_incoming_group': summary['removed_source_uncertain'],
    }
    reasons = [name for name in PRESERVATION_REASONS if flags[name]]
    return {'status': 'needs_resolution' if reasons else 'no_detected_structural_conflict',
            'reasons': reasons, 'review_required': True}


def validate_preservation_review(value, horizons):
    """Validate the optional advisory extension; old receipts may omit it entirely."""
    if (not isinstance(value, dict) or set(value) != {'schema_version', 'apply_supported', 'horizons'}
            or value['schema_version'] != PRESERVATION_REVIEW_SCHEMA or value['apply_supported'] is not False
            or not isinstance(value['horizons'], dict) or set(value['horizons']) != set(horizons)):
        raise ValueError('Invalid preservation review identity or scope.')
    for row in value['horizons'].values():
        if (not isinstance(row, dict) or set(row) != {'status', 'reasons', 'review_required'}
                or row['review_required'] is not True or not isinstance(row['reasons'], list)
                or len(row['reasons']) > len(PRESERVATION_REASONS)
                or any(not isinstance(reason, str) or reason not in PRESERVATION_REASONS for reason in row['reasons'])
                or len(set(row['reasons'])) != len(row['reasons'])
                or row['status'] != ('needs_resolution' if row['reasons'] else 'no_detected_structural_conflict')):
            raise ValueError('Invalid preservation review conclusions.')
    return copy.deepcopy(value)


def classify_horizon_content(row):
    """Classify current content from its writer, independently of origin/link changes."""
    if not row or 'provenance' not in row:
        return {'classification': 'unknown', 'reason': 'No recorded current-content writer.', 'origin_kind': None}
    try:
        provenance = validate_provenance(row['provenance'])
    except (ValueError, TypeError):
        return {'classification': 'unknown', 'reason': 'Invalid provenance; no writer inference.', 'origin_kind': None}
    origin, content = provenance['origin'], provenance['last_content_write']
    origin_kind = origin['kind'] if origin else None
    if content is None:
        kind, reason = 'unknown', 'Current content was not attributed; origin or link activity cannot substitute.'
    elif content['kind'] == 'explicit':
        kind, reason = ('explicit_correction', 'An explicit edit changed originally derived content.') if origin_kind == 'hierarchy' else (
            'explicit_content', 'The current content has an explicit writer; older origin may be unknown.')
    else:
        kind, reason = 'derived', 'Current content was materialized by a recorded hierarchy refresh.'
    return {'classification': kind, 'reason': reason, 'origin_kind': origin_kind}


def _text_preview(text):
    return {'text': text[:TEXT_PREVIEW_CHARS], 'text_chars': len(text),
            'text_truncated': len(text) > TEXT_PREVIEW_CHARS,
            'text_sha256': hashlib.sha256(text.encode('utf-8')).hexdigest()}


def build_horizon_refresh_preview(stores, ledger, projection, source_version, *,
                                  effective_sync, recording, view='all', offset=0, limit=50):
    """Compare current rows with a capped candidate; no sync, IDs, write or apply handle."""
    if view not in {'all', *HORIZON_FIELDS} or type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError('Use horizon/all, offset >= 0 and limit 1..200.')
    if effective_sync not in ('legacy', 'preserve') or recording not in ('off', 'record'):
        raise ValueError('Unknown horizon policy.')
    fields = set(HORIZON_FIELDS.values())
    if set(stores) != fields or set(projection) != {'candidates', 'caps', 'omitted_by_cap'}:
        raise ValueError('Incomplete horizon preview snapshot.')
    for group in projection.values():
        if not isinstance(group, dict) or set(group) != fields:
            raise ValueError('Projection fields do not match horizon stores.')
    for field in fields:
        if any(type(values) is not list or any(not isinstance(text, str) for text in values)
               for values in (stores[field], projection['candidates'][field])):
            raise ValueError('Preview requires lists of text.')
        if any(type(n) is not int or n < 0 for n in (projection['caps'][field], projection['omitted_by_cap'][field])):
            raise ValueError('Invalid projection cap/count.')
        if len(projection['candidates'][field]) > projection['caps'][field]:
            raise ValueError('Candidate exceeds its declared projection cap.')
    # No wall-clock time in the fingerprint: equal snapshots compare equal.
    frozen = {'stores': stores, 'identity': ledger.export() if ledger else None,
              'epoch': ledger.epoch if ledger else None, 'projection': projection,
              'source_version': source_version, 'sync': effective_sync, 'recording': recording}
    version = hashlib.sha256(json.dumps(frozen, sort_keys=True, ensure_ascii=False, allow_nan=False,
                                       separators=(',', ':')).encode('utf-8')).hexdigest()
    entries, summaries, reviews = [], {}, {}
    for horizon, field in HORIZON_FIELDS.items():
        if view not in ('all', horizon):
            continue
        current, incoming = stores[field], projection['candidates'][field]
        metadata = ledger.rows[field] if ledger else []
        aligned = bool(ledger) and [r.get('text') for r in metadata] == current
        metadata_status = 'aligned' if aligned else 'out_of_sync' if ledger else 'unavailable'
        counts = Counter()
        retained_text = Counter()
        current_rows = []
        for index, text in enumerate(current):
            row = metadata[index] if aligned else None
            classification = classify_horizon_content(row)
            counts[classification['classification']] += 1
            keep = classification['classification'] != 'derived'
            if keep:
                retained_text[text] += 1
            content = row['provenance']['last_content_write'] if classification['classification'] == 'derived' else None
            relation = ('same_snapshot' if content.get('source_version') == source_version else 'different_snapshot') if (
                classification['classification'] == 'derived' and content and content.get('source_id') == 'hierarchical_tasks'
                and content.get('source_version') is not None) else 'unknown'
            current_rows.append(dict(_text_preview(text), **classification, kind='current', horizon=horizon,
                entry_id=row['entry_id'] if row else None, entry_version=ledger.version(row) if row else None,
                goal_uid=row.get('goal_uid') if row else None, metadata_status=metadata_status,
                proposal='keep_candidate' if keep else 'refresh_candidate', source_relation=relation,
                freshness='unknown'))
        entries.extend(current_rows)
        for index, text in enumerate(incoming):
            entries.append(dict(_text_preview(text), kind='incoming', horizon=horizon,
                candidate_index=index, proposal='incoming_candidate', source_version=source_version,
                entry_id=None, freshness='unknown'))
        keep_count = len(current) - counts['derived']
        overlap = sum(retained_text[text] for text in incoming)
        combined = keep_count + len(incoming)
        summaries[horizon] = {'current_count': len(current), 'classifications': dict(counts),
            'keep_candidates': keep_count, 'refresh_candidates': counts['derived'],
            'incoming_candidates': len(incoming), 'incoming_omitted_by_cap': projection['omitted_by_cap'][field],
            'cap': projection['caps'][field], 'combined_before_overlap_resolution': combined,
            'cap_overflow': max(0, combined-projection['caps'][field]),
            'equal_text_overlap_pairs': overlap, 'overlap_is_identity': False,
            'removed_source_uncertain': bool(counts['derived'] and not incoming),
            'legacy_result_count': len(incoming), 'preserve_result_count': len(current),
            'effective_result_count': len(incoming) if effective_sync == 'legacy' else len(current),
            'metadata_status': metadata_status}
        reviews[horizon] = assess_horizon_preservation(current_rows, summaries[horizon])
    return {'schema_version': PREVIEW_SCHEMA, 'snapshot_version': version, 'view': view,
            'read_only': True, 'apply_supported': False, 'effective_sync': effective_sync,
            'provenance_recording': recording, 'source_id': 'hierarchical_tasks', 'source_version': source_version,
            'preservation_review': {'schema_version': PRESERVATION_REVIEW_SCHEMA, 'apply_supported': False, 'horizons': reviews},
            'summaries': summaries, 'total': len(entries), 'offset': offset, 'limit': limit,
            'omitted_before': min(offset, len(entries)), 'omitted_after': max(0, len(entries)-offset-limit),
            'entries': copy.deepcopy(entries[offset:offset+limit]),
            'limitations': ['Counts describe a hypothetical keep-plus-refresh comparison, not an executable merged plan.',
                'Whole-source hashes, equal text and list positions do not identify the same task across revisions.',
                'No old IDs, provenance, settings or content are changed. This fingerprint is not an apply authorization.',
                'Unknown current writers stay unknown; recent edits/links and source equality do not prove freshness.']}
