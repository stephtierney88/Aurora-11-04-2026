"""Explicit navigation revisions using the archive gate and immutable edit evidence."""
import hashlib
import json

from aurora_execution_history import ordinary
from aurora_recording_gate import RecordingGate
from aurora_transcript_archive import read_bytes, publish_file, guard, identity
from aurora_transcript_catalog import _fields, utc_time
from aurora_transcript_metadata import EDIT_ID, VERSION
from aurora_transcript_navigation import normalize_navigation, preview_navigation
from aurora_transcript_store import canonical, digest, utc_now

MAX_RECORD_BYTES = 128 * 1024
REQUEST_FIELDS = {'conversation_id', 'catalog_version', 'parent_version', 'parent_revision_id', 'draft'}


def _hash(value, *, optional=False):
    if optional and value is None:
        return value
    if not isinstance(value, str) or not VERSION.fullmatch(value):
        raise ValueError('Use an exact 64-character version/hash; null means no current navigation.')
    return value


def _edit_id(value):
    if not isinstance(value, str) or not EDIT_ID.fullmatch(value):
        raise ValueError('Use a 32-character lowercase hex navigation edit ID.')
    return value


def _encoded(value):
    raw = (canonical(value) + '\n').encode('utf-8')
    if len(raw) > MAX_RECORD_BYTES:
        raise ValueError('Navigation evidence exceeds the 128 KiB record bound.')
    return raw


def _request(value):
    _fields(value, REQUEST_FIELDS, REQUEST_FIELDS)
    identity(value['conversation_id']); _hash(value['catalog_version'])
    _hash(value['parent_version'], optional=True); _hash(value['parent_revision_id'], optional=True)
    if (value['parent_version'] is None) != (value['parent_revision_id'] is None):
        raise ValueError('Navigation predecessor version and revision must agree.')
    draft = normalize_navigation(value['draft'])
    if draft != value['draft'] or draft['conversation_id'] != value['conversation_id']:
        raise ValueError('Navigation request has noncanonical or mismatched draft evidence.')
    return value


class NavigationStore:
    """One offline mutation authority for worker/CLI and future GUI navigation edits."""
    def __init__(self, archive):
        self.archive = archive

    def _head_path(self, cid):
        return self.archive.root / ('navigation-head-' + identity(cid) + '.json')

    def _revision_path(self, revision_id):
        return self.archive.root / ('navigation-revision-' + _hash(revision_id) + '.json')

    def _edit_path(self, edit_id, kind):
        return self.archive.root / ('navigation-edit-' + _edit_id(edit_id) + '.' + kind + '.json')

    def _read_revision(self, cid, revision_id):
        value = json.loads(read_bytes(self._revision_path(revision_id), MAX_RECORD_BYTES))
        _fields(value, {'version', 'revision_id', 'request'}, {'version', 'revision_id', 'request'})
        if type(value['version']) is not int or value['version'] != 1:
            raise ValueError('Unsupported navigation revision version.')
        request = _request(value['request'])
        if request['conversation_id'] != cid or value['revision_id'] != revision_id or digest(request) != revision_id:
            raise ValueError('Navigation revision identity/digest differs.')
        return value

    def _read_intent(self, cid, edit_id):
        value = json.loads(read_bytes(self._edit_path(edit_id, 'intent'), MAX_RECORD_BYTES))
        fields = {'version', 'edit_id', 'request', 'request_hash', 'before_version', 'after_version',
                  'after_revision_id', 'changed', 'created_at', 'intent_hash'}
        _fields(value, fields, fields)
        content = {k:v for k,v in value.items() if k != 'intent_hash'}
        request = _request(value['request'])
        if type(value['version']) is not int or value['version'] != 1 or value['edit_id'] != edit_id or request['conversation_id'] != cid:
            raise ValueError('Navigation edit identity differs.')
        if value['intent_hash'] != digest(content) or value['request_hash'] != digest(request):
            raise ValueError('Navigation edit digest differs.')
        for key in ('before_version', 'after_version', 'after_revision_id'):
            _hash(value[key], optional=key == 'before_version')
        if type(value['changed']) is not bool or value['before_version'] != request['parent_version']:
            raise ValueError('Invalid navigation edit version transition.')
        if value['after_revision_id'] != (value['request_hash'] if value['changed'] else request['parent_revision_id']):
            raise ValueError('Navigation edit revision transition differs.')
        expected_after = hashlib.sha256(_encoded(self._head_record(cid, edit_id, value['after_revision_id']))).hexdigest() if value['changed'] else value['before_version']
        if value['after_version'] != expected_after:
            raise ValueError('Navigation edit head digest differs.')
        utc_time(value['created_at'])
        return value

    @staticmethod
    def _head_record(cid, edit_id, revision_id):
        return dict(version=1, conversation_id=cid, edit_id=edit_id, revision_id=revision_id)

    def _head(self, cid):
        path = self._head_path(cid)
        if not path.exists() and not path.is_symlink():
            return None, None, None
        raw = read_bytes(path, MAX_RECORD_BYTES); head = json.loads(raw)
        fields = {'version', 'conversation_id', 'edit_id', 'revision_id'}
        _fields(head, fields, fields)
        if type(head['version']) is not int or head['version'] != 1 or head['conversation_id'] != cid:
            raise ValueError('Navigation head identity differs.')
        revision = self._read_revision(cid, head['revision_id'])
        intent = self._read_intent(cid, head['edit_id']); version = hashlib.sha256(raw).hexdigest()
        if not intent['changed'] or intent['after_version'] != version or intent['after_revision_id'] != head['revision_id']:
            raise ValueError('Navigation head does not match its publication intent.')
        return head, version, revision

    def _receipt(self, intent):
        path = self._edit_path(intent['edit_id'], 'receipt')
        if not path.exists() and not path.is_symlink():
            return None
        value = json.loads(read_bytes(path, MAX_RECORD_BYTES))
        fields = {'version', 'edit_id', 'intent_hash', 'status', 'completed_at', 'receipt_hash'}
        _fields(value, fields, fields)
        content = {k:v for k,v in value.items() if k != 'receipt_hash'}
        if type(value['version']) is not int or value['version'] != 1 or value['edit_id'] != intent['edit_id'] or value['intent_hash'] != intent['intent_hash']:
            raise ValueError('Navigation receipt identity differs.')
        if value['receipt_hash'] != digest(content) or value['status'] != ('applied' if intent['changed'] else 'unchanged'):
            raise ValueError('Navigation receipt digest/status differs.')
        utc_time(value['completed_at'])
        return value

    def current(self, cid):
        identity(cid); ordinary(self.archive.root, directory=True)
        with RecordingGate(self.archive.root):
            head, version, revision = self._head(cid)
            catalog, catalog_version = self.archive._catalog(cid)
            if head is None:
                return dict(status='empty', navigation_version=None, revision_id=None, draft=None,
                            catalog_version=catalog_version, scope='No current navigation pointer; this does not scan for orphan edits.')
            receipt = self._receipt(self._read_intent(cid, head['edit_id']))
            return dict(status='available', navigation_version=version, revision_id=head['revision_id'],
                        edit_id=head['edit_id'], draft=revision['request']['draft'],
                        catalog_version=catalog_version, source_catalogue_matches=catalog_version == revision['request']['catalog_version'],
                        publication_status=receipt['status'] if receipt else 'uncertain',
                        scope='Navigation metadata only. Current pointer does not prove a completed publication receipt or verified source bodies.')

    def revision(self, cid, revision_id):
        identity(cid); ordinary(self.archive.root, directory=True)
        with RecordingGate(self.archive.root):
            result = self._read_revision(cid, revision_id)
        return dict(result, status='verified_revision', scope='Immutable navigation request metadata only; no parent traversal, source read, activation or attachment.')

    def browse(self, cid, *, revision_id=None, expected_catalog=None, **filters):
        """One frozen metadata card page; explicit revision reads never activate it."""
        identity(cid); ordinary(self.archive.root, directory=True)
        with RecordingGate(self.archive.root):
            catalog, catalog_version = self.archive._catalog(cid)
            if catalog is None:raise ValueError('Catalogue is missing.')
            if expected_catalog is not None and _hash(expected_catalog) != catalog_version:
                raise ValueError('Catalogue changed; explicitly reload navigation metadata.')
            navigation_version=None; publication_status='not_checked'; edit_id=None
            source_mode='selected_revision' if revision_id is not None else 'current_at_load'
            if revision_id is None:
                head,navigation_version,revision=self._head(cid)
                if head is None:
                    return dict(status='empty',catalog_version=catalog_version,hits=[],total=0,next_offset=None,
                                scope='No current navigation pointer. No archive bodies or orphan revisions were scanned.')
                revision_id=head['revision_id'];edit_id=head['edit_id']
                receipt=self._receipt(self._read_intent(cid,edit_id))
                publication_status=receipt['status'] if receipt else 'uncertain'
            else:revision=self._read_revision(cid,revision_id)
            result=preview_navigation(catalog,revision['request']['draft'],**filters)
            return dict(result,status='ok',revision_id=revision_id,navigation_version=navigation_version,
                        source_mode=source_mode,publication_status=publication_status,edit_id=edit_id,
                        catalog_version=catalog_version,source_catalog_version=revision['request']['catalog_version'],
                        source_catalogue_matches=revision['request']['catalog_version']==catalog_version,
                        parent_revision_id=revision['request']['parent_revision_id'])

    def _plan(self, cid, expected_catalog, expected_navigation, draft):
        identity(cid); _hash(expected_catalog); _hash(expected_navigation, optional=True)
        catalog, catalog_version = self.archive._catalog(cid)
        if catalog is None or catalog_version != expected_catalog:
            raise ValueError('Catalogue changed or missing; refresh before publication.')
        head, version, revision = self._head(cid)
        if version != expected_navigation:
            raise ValueError('Navigation changed; refresh before publication.')
        normalized = normalize_navigation(draft)
        preview = preview_navigation(catalog, normalized, limit=1)
        request = dict(conversation_id=cid, catalog_version=expected_catalog, parent_version=version,
                       parent_revision_id=head['revision_id'] if head else None, draft=normalized)
        changed = revision is None or revision['request']['draft'] != normalized or revision['request']['catalog_version'] != expected_catalog
        return dict(request=request, request_hash=digest(request), before_version=version, changed=changed,
                    after_revision_id=digest(request) if changed else head['revision_id'],
                    counts={k:preview[k] for k in ('chapter_count', 'collection_count', 'catalogued_segments')})

    def preview(self, cid, expected_catalog, expected_navigation, draft):
        ordinary(self.archive.root, directory=True)
        with RecordingGate(self.archive.root):
            plan = self._plan(cid, expected_catalog, expected_navigation, draft)
        return dict(plan, status='preview', scope='Publishes navigation metadata only. Originals and catalogue bytes remain unchanged; nothing is attached.')

    def _status(self, cid, edit_id):
        intent = self._read_intent(cid, edit_id); receipt = self._receipt(intent)
        head, current, revision = self._head(cid)
        target = self._revision_path(intent['after_revision_id'])
        revision_present = target.exists() or target.is_symlink()
        if revision_present:
            self._read_revision(cid, intent['after_revision_id'])
        if receipt and not revision_present:
            raise ValueError('Completed navigation receipt has a missing revision.')
        return dict(status=receipt['status'] if receipt else 'uncertain', edit_id=edit_id, conversation_id=cid,
                    request_hash=intent['request_hash'], before_version=intent['before_version'], after_version=intent['after_version'],
                    after_revision_id=intent['after_revision_id'], revision_present=revision_present,
                    current_version=current, current_matches='after' if current == intent['after_version'] else
                    'before' if current == intent['before_version'] else 'different_or_missing',
                    created_at=intent['created_at'], completed_at=receipt['completed_at'] if receipt else None,
                    replay_allowed=False, scope='Inspect-only publication evidence; matching bytes never resolve a missing receipt.')

    def status(self, cid, edit_id):
        identity(cid); ordinary(self.archive.root, directory=True)
        with RecordingGate(self.archive.root):
            return self._status(cid, edit_id)

    def publish(self, cid, expected_catalog, expected_navigation, draft, *, edit_id, preview_hash, check=None):
        """Reserve once, write immutable revision, replace pointer, then publish receipt."""
        check = guard(check); check(); identity(cid); _hash(preview_hash)
        ordinary(self.archive.root, directory=True)
        intent_path = self._edit_path(edit_id, 'intent'); receipt_path = self._edit_path(edit_id, 'receipt')
        with RecordingGate(self.archive.root, exclusive=True):
            if intent_path.exists() or intent_path.is_symlink():
                intent = self._read_intent(cid, edit_id)
                request = dict(intent['request'], catalog_version=expected_catalog, parent_version=expected_navigation,
                               draft=normalize_navigation(draft))
                if digest(request) != intent['request_hash'] or preview_hash != intent['request_hash']:
                    raise ValueError('Navigation edit ID conflicts with a different request.')
                return dict(self._status(cid, edit_id), duplicate=True)
            if receipt_path.exists() or receipt_path.is_symlink():
                raise ValueError('Navigation receipt exists without its intent; inspect before proceeding.')
            plan = self._plan(cid, expected_catalog, expected_navigation, draft)
            if plan['request_hash'] != preview_hash:
                raise ValueError('Navigation preview no longer matches the requested publication.')
            head_raw = _encoded(self._head_record(cid, edit_id, plan['after_revision_id']))
            intent = dict(version=1, edit_id=edit_id, **{k:plan[k] for k in
                ('request', 'request_hash', 'before_version', 'after_revision_id', 'changed')},
                after_version=hashlib.sha256(head_raw).hexdigest() if plan['changed'] else plan['before_version'], created_at=utc_now())
            intent['intent_hash'] = digest(intent); intent_raw = _encoded(intent)
            revision = dict(version=1, revision_id=plan['after_revision_id'], request=plan['request'])
            try:
                publish_file(intent_path, [intent_raw], check=check); check()
                if self.archive._catalog(cid)[1] != expected_catalog or self._head(cid)[1] != expected_navigation:
                    raise ValueError('Catalogue/navigation changed after reservation.')
                if plan['changed']:
                    path = self._revision_path(plan['after_revision_id'])
                    if path.exists() or path.is_symlink():
                        if self._read_revision(cid, plan['after_revision_id']) != revision:
                            raise ValueError('Existing immutable navigation revision differs.')
                    else:
                        publish_file(path, [_encoded(revision)], check=check)
                    if self._read_revision(cid, plan['after_revision_id']) != revision:
                        raise ValueError('Navigation revision readback differs.')
                    check()
                    if self.archive._catalog(cid)[1] != expected_catalog or self._head(cid)[1] != expected_navigation:
                        raise ValueError('Catalogue/navigation changed before pointer publication.')
                    publish_file(self._head_path(cid), [head_raw], replace=True, check=check)
                if self._head(cid)[1] != intent['after_version']:
                    raise ValueError('Navigation pointer readback differs.')
                receipt = dict(version=1, edit_id=edit_id, intent_hash=intent['intent_hash'],
                               status='applied' if plan['changed'] else 'unchanged', completed_at=utc_now())
                receipt['receipt_hash'] = digest(receipt)
                publish_file(receipt_path, [_encoded(receipt)], check=check)
                return dict(self._status(cid, edit_id), duplicate=False)
            except Exception as error:
                return dict(status='uncertain', edit_id=edit_id, conversation_id=cid, error=str(error),
                            before_version=intent['before_version'], after_version=intent['after_version'],
                            after_revision_id=intent['after_revision_id'], replay_allowed=False,
                            scope='Inspect this navigation edit ID. No automatic retry after reservation.')
