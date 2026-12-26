"""Trusted scoped-write identity and existing-journal target exclusion; no new ledger."""
from dataclasses import dataclass,field
import hashlib
import json
from pathlib import Path

from aurora_direct_files import checked_directory_identity
from aurora_execution_history import canonical


def target_key(plan,workspace_identity,target_identity):
    value=json.loads(plan.wire)
    return dict(target=str(Path(value['target'])).casefold(),
        workspace=checked_directory_identity(workspace_identity),file=checked_directory_identity(target_identity))


@dataclass(frozen=True)
class DirectWriteGuard:
    """Host-only immutable hook. Never decoded from a model/direct request."""
    key_bytes: bytes
    intent_sha256: str
    check: object=field(repr=False)
    before_dispatch: object=field(repr=False)

    def validate(self,plan):
        value=json.loads(plan.wire);key=json.loads(self.key_bytes)
        if (type(self.key_bytes) is not bytes or set(key)!={'target','workspace','file'}
                or canonical(key)!=self.key_bytes or value['request']['operation']!='write_file'
                or value['request']['payload']['expected_sha256']=='absent'
                or target_key(plan,key['workspace'],key['file'])!=key
                or self.intent_sha256!=hashlib.sha256(plan.wire).hexdigest()
                or not callable(self.check) or not callable(self.before_dispatch)):
            raise ValueError('Exact trusted replacement guard required.')
        return key


def write_blockers(journal,key,*,request_id):
    """Read the existing gated journal, bounded and conservative on unscoped uncertainty.

    A reservation lacking the target stage may have lost its acknowledgement. It
    blocks all new scoped writes in this owner, rather than allowing another ID.
    Legacy execution is unchanged. Caller holds the route lock for admission.
    """
    from aurora_direct_routes import CLIENT_ID
    blocked=[]
    with journal._lock:
        if len(journal._entries)>4096:raise ValueError('Scoped-write inspection capacity exceeded; preserve the journal.')
        for (client,rid),entry in journal._entries.items():
            if client!=CLIENT_ID or rid==request_id:continue
            if entry['admission'].get('command_name','').upper()!='DIRECT_WRITE_FILE':continue
            terminal=entry.get('terminal_receipt')
            if terminal and terminal.get('durable_completion') is True and terminal.get('status') in ('file_written','not_dispatched'):continue
            guards=[p['payload']['target'] for p in entry.get('progress',[]) if p['progress_id']=='scoped_write_target']
            if not guards or any(g['target']==key['target'] or g['file']==key['file'] for g in guards):blocked.append(rid)
    if blocked:raise ValueError('Unresolved direct write blocks this target; inspect existing receipts, never rekey.')
