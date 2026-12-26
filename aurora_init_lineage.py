"""Metadata-only Init load/assembly evidence; never selects or injects context."""
import copy
import datetime
import hashlib
import io
from pathlib import Path


def text_digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def snapshot_init(runtime):
    """Internal request snapshot; its text is never included in accounting metadata."""
    with runtime.GOAL_LOCK, runtime.HISTORY_LOCK:
        return dict(text=runtime.normalize_text_content(runtime.init_prompt).strip(),cap=runtime.MAX_INIT_PROMPT_CHARS,
            load=copy.deepcopy(runtime.runtime_state.get('init_load_evidence')),
            startup=copy.deepcopy(runtime.runtime_state.get('init_startup_attempt')))


def loaded_record(text, kind, **metadata):
    """Record actual loaded text separately from its original bytes/source recipe."""
    return dict(kind=kind, loaded_text_sha256=text_digest(text), normalized_text_sha256=text_digest(text.strip()), loaded_chars=len(text),
                loaded_at=datetime.datetime.now(datetime.timezone.utc).isoformat(), **metadata)


def read_init_file(path):
    """One byte snapshot, with the legacy encoding order/newline/strip behavior."""
    raw=Path(path).read_bytes()
    for encoding in ('utf-8', 'utf-8-sig', 'cp1252', 'latin-1'):
        try:
            # TextIOWrapper preserves the previous universal-newline semantics.
            with io.TextIOWrapper(io.BytesIO(raw),encoding=encoding) as stream:
                text=stream.read().strip()
            break
        except UnicodeDecodeError:
            continue
    return text,loaded_record(text,'startup_file',source_handle='init-file:'+text_digest(str(Path(path).resolve())),
        bytes_sha256=hashlib.sha256(raw).hexdigest(),byte_count=len(raw),encoding=encoding,
        freshness='loaded_snapshot_only_current_file_not_rechecked')


def composed_record(text, records, *, previous_text=None):
    """Selected immutable sources, plus a predecessor when adding to existing Init."""
    return loaded_record(text,'selected_sources',sources=[dict(source_id=row['id'],digest=row['digest']) for row in records[:128]],
        source_count=len(records),sources_omitted=max(0,len(records)-128),
        predecessor_text_sha256=text_digest(previous_text) if previous_text is not None else None,
        composition='add_to_existing' if previous_text is not None else 'selected_files_only',
        freshness='immutable_loaded_versions_not_original_file_freshness')


def assembly_evidence(text, inserted, *, cap, enabled, load=None, startup=None):
    """Explain the exact normalized Init substring used by the system builder."""
    load=load or {}
    matches=load.get('normalized_text_sha256')==text_digest(text)
    return dict(loaded_text_sha256=text_digest(text),loaded_chars=len(text),configured_character_cap=cap,
        inserted_text_sha256=text_digest(inserted),inserted_chars=len(inserted),
        truncated=bool(enabled and inserted!=text),enabled=bool(enabled),
        reason='included_in_base_system' if inserted else 'disabled_for_this_build' if not enabled else 'loaded_init_empty',
        source_status='matches_observed_load' if matches else 'unknown_loaded_text_changed_or_unobserved',
        load=copy.deepcopy(load) if matches else None,startup_attempt=copy.deepcopy(startup),
        scope='Frozen assembled base-system Init only. History Init entries are separate; no provider acceptance or current-file freshness claim.')


def format_init_lineage(evidence):
    if evidence.get('error'):
        return 'INIT SOURCE — evidence unavailable; request assembly unchanged.'
    load=evidence.get('load') or {}
    lines=['INIT SOURCE — frozen assembled evidence',
        f"{evidence['reason']} · {evidence['inserted_chars']} inserted characters / {evidence['loaded_chars']} loaded · truncated={evidence['truncated']}",
        f"Source: {evidence['source_status']} · {load.get('kind','unknown')} · {load.get('freshness','freshness unknown')}",
        f"Loaded text SHA-256: {evidence['loaded_text_sha256']}"]
    for source in load.get('sources',[]):
        lines.append(f"  {source['source_id']} · {source['digest']}")
    lines.append(evidence['scope'])
    return '\n'.join(lines)
