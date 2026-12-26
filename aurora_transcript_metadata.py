"""Versioned catalogue labels; immutable edit intents/receipts, never body mutation."""
import copy
import hashlib
import json
import re

from aurora_execution_history import ordinary
from aurora_recording_gate import RecordingGate
from aurora_transcript_archive import MAX_CATALOG_BYTES, read_bytes, publish_file, guard, identity
from aurora_transcript_catalog import normalize_catalog, _text, _words
from aurora_transcript_store import canonical, digest, utc_now

EDIT_ID=re.compile(r'[0-9a-f]{32}\Z')
VERSION=re.compile(r'[0-9a-f]{64}\Z')
MAX_EDIT_BYTES=256*1024
FIELDS=('title','description','keywords','participants')


def normalize_changes(changes,segment_id=None):
    fields=FIELDS if segment_id is not None else (*FIELDS,'project_id')
    if not isinstance(changes,dict) or not changes or set(changes)-set(fields):
        raise ValueError('Only supported display metadata fields may be edited.')
    result={}
    for key,value in changes.items():
        if key in ('keywords','participants'):
            result[key]=_words(value,key,12 if key=='keywords' else 32,40 if key=='keywords' else 80)
        else:result[key]=_text(value,key,500 if key=='description' else 160,required=key=='title' and segment_id is None)
    return result


class MetadataEditor:
    def __init__(self,archive):self.archive=archive

    def _path(self,edit_id,kind):
        if not isinstance(edit_id,str) or not EDIT_ID.fullmatch(edit_id):raise ValueError('Use a 32-character lowercase hex edit ID.')
        return self.archive.root/('catalog-edit-'+edit_id+'.'+kind+'.json')

    def _target(self,catalog,sid):
        if sid is None:return catalog,(*FIELDS,'project_id')
        identity(sid)
        for row in catalog['segments']:
            if row['segment_id']==sid:return row,FIELDS
        raise ValueError('Unknown catalogue segment.')

    def _plan(self,cid,expected_version,changes,sid):
        identity(cid)
        if not isinstance(expected_version,str) or not VERSION.fullmatch(expected_version):raise ValueError('An exact catalogue version is required.')
        catalog,version=self.archive._catalog(cid)
        if catalog is None:raise ValueError('Catalogue is missing.')
        if version!=expected_version:raise ValueError('Catalogue changed. Refresh before preparing another edit.')
        target,fields=self._target(catalog,sid)
        changes=normalize_changes(changes,sid)
        before={k:copy.deepcopy(target[k]) for k in fields};updated=copy.deepcopy(catalog)
        self._target(updated,sid)[0].update(copy.deepcopy(changes));updated=normalize_catalog(updated)
        after={k:copy.deepcopy(self._target(updated,sid)[0][k]) for k in fields}
        request=dict(conversation_id=cid,segment_id=sid,expected_version=expected_version,changes={k:after[k] for k in changes})
        raw=(canonical(updated)+'\n').encode('utf-8')
        if len(raw)>MAX_CATALOG_BYTES:raise ValueError('Edited catalogue exceeds byte bound.')
        changed=before!=after
        return dict(**request,request_hash=digest(request),before=before,after=after,changed=changed,
            before_version=version,after_version=hashlib.sha256(raw).hexdigest() if changed else version),raw

    def preview(self,cid,expected_version,changes,*,segment_id=None):
        ordinary(self.archive.root,directory=True)
        with RecordingGate(self.archive.root):plan,_=self._plan(cid,expected_version,changes,segment_id)
        return dict(plan,status='preview',scope='Display metadata only. IDs, events, timestamps, hashes and body locators are unchanged.')

    def _read_intent(self,path,cid):
        value=json.loads(read_bytes(path,MAX_EDIT_BYTES))
        if not isinstance(value,dict):raise ValueError('Metadata edit intent must be an object.')
        content={k:v for k,v in value.items() if k!='intent_hash'}
        if value.get('conversation_id')!=cid or value.get('intent_hash')!=digest(content):raise ValueError('Metadata edit intent is corrupt or belongs to another catalogue.')
        if value.get('version')!=1 or value.get('edit_id')!=path.name[13:45]:raise ValueError('Unsupported metadata edit intent identity.')
        for key in ('before_version','after_version','request_hash'):
            if not isinstance(value.get(key),str) or not VERSION.fullmatch(value[key]):raise ValueError('Invalid metadata edit digest.')
        if value.get('segment_id') is not None:identity(value['segment_id'])
        for key in ('changes','before','after'):normalize_changes(value.get(key),value.get('segment_id'))
        request={k:value.get(k) for k in ('conversation_id','segment_id','expected_version','changes')}
        if digest(request)!=value['request_hash'] or value['expected_version']!=value['before_version']:raise ValueError('Metadata edit request evidence differs.')
        return value

    def _status(self,cid,edit_id):
        intent=self._read_intent(self._path(edit_id,'intent'),cid);receipt_path=self._path(edit_id,'receipt')
        catalog,current_version=self.archive._catalog(cid)
        current_match='after' if current_version==intent['after_version'] else 'before' if current_version==intent['before_version'] else 'different_or_missing'
        completed_at=None
        if receipt_path.exists() or receipt_path.is_symlink():
            receipt=json.loads(read_bytes(receipt_path,MAX_EDIT_BYTES))
            if not isinstance(receipt,dict):raise ValueError('Metadata edit receipt must be an object.')
            content={k:v for k,v in receipt.items() if k!='receipt_hash'}
            if receipt.get('version')!=1 or receipt.get('receipt_hash')!=digest(content) or receipt.get('intent_hash')!=intent['intent_hash'] or receipt.get('edit_id')!=edit_id or receipt.get('status') not in ('applied','unchanged'):
                raise ValueError('Metadata edit receipt is corrupt.')
            status=receipt['status'];completed_at=receipt.get('completed_at')
        else:status='uncertain'
        return dict(status=status,edit_id=edit_id,conversation_id=cid,segment_id=intent['segment_id'],
            before=intent['before'],after=intent['after'],before_version=intent['before_version'],after_version=intent['after_version'],
            current_version=current_version,current_catalogue_matches=current_match,request_hash=intent['request_hash'],
            created_at=intent.get('created_at'),completed_at=completed_at,
            replay_allowed=False,scope='Metadata edit evidence only; matching current bytes do not resolve an interrupted receipt.')

    def status(self,cid,edit_id):
        identity(cid);ordinary(self.archive.root,directory=True)
        with RecordingGate(self.archive.root):return self._status(cid,edit_id)

    def apply(self,cid,expected_version,changes,*,segment_id=None,edit_id,preview_hash,check=None):
        """Reserve before publication. Any interrupted reserved edit is inspection-only."""
        check=guard(check);check();identity(cid);ordinary(self.archive.root,directory=True)
        intent_path=self._path(edit_id,'intent')
        if not isinstance(preview_hash,str) or not VERSION.fullmatch(preview_hash):raise ValueError('An exact preview hash is required.')
        with RecordingGate(self.archive.root,exclusive=True):
            if intent_path.exists() or intent_path.is_symlink():
                intent=self._read_intent(intent_path,cid)
                request=dict(conversation_id=cid,segment_id=segment_id,expected_version=expected_version,changes=normalize_changes(changes,segment_id))
                if digest(request)!=intent['request_hash'] or preview_hash!=intent['request_hash']:raise ValueError('Edit ID conflicts with a different request.')
                return dict(self._status(cid,edit_id),duplicate=True)
            plan,raw=self._plan(cid,expected_version,changes,segment_id)
            if preview_hash!=plan['request_hash']:raise ValueError('Preview no longer matches these changes.')
            intent=dict(plan,version=1,edit_id=edit_id,created_at=utc_now());intent['intent_hash']=digest(intent)
            encoded=(canonical(intent)+'\n').encode('utf-8')
            if len(encoded)>MAX_EDIT_BYTES:raise ValueError('Metadata edit evidence exceeds byte bound.')
            # Refuse an unrelated receipt before reserving the edit ID.
            receipt_path=self._path(edit_id,'receipt')
            if receipt_path.exists() or receipt_path.is_symlink():raise ValueError('Edit receipt exists without its intent; inspect before proceeding.')
            try:
                publish_file(intent_path,[encoded],check=check)
                check()
                if self.archive._catalog(cid)[1]!=expected_version:raise ValueError('Catalogue changed after reservation.')
                if plan['changed']:publish_file(self.archive.catalog_path(cid),[raw],replace=True,check=check)
                if self.archive._catalog(cid)[1]!=plan['after_version']:raise ValueError('Metadata publication readback differs.')
                receipt=dict(version=1,edit_id=edit_id,intent_hash=intent['intent_hash'],status='applied' if plan['changed'] else 'unchanged',completed_at=utc_now())
                receipt['receipt_hash']=digest(receipt);publish_file(receipt_path,[(canonical(receipt)+'\n').encode('utf-8')],check=check)
                return dict(self._status(cid,edit_id),duplicate=False)
            except Exception as error:
                # Do not turn a receipt/write failure into permission to replay.
                return dict(status='uncertain',edit_id=edit_id,conversation_id=cid,segment_id=segment_id,
                    error=str(error),before_version=plan['before_version'],after_version=plan['after_version'],
                    before=plan['before'],after=plan['after'],replay_allowed=False,
                    scope='Inspect this edit ID and current metadata. No automatic retry after reservation.')
