"""Bounded read-only job history subprocess; no save, delete, start or replay."""
import json
import math
import sys
import threading

from aurora_agent_manifest import _root, _unique_object
from aurora_execution_history import canonical
from aurora_execution_history_job import HistoryJob
from aurora_job_history import OfflineJobHistory, HANDLE, HASH, MAX_BYTES
from aurora_model_job_history import ModelJobHistory

FAMILIES = {'synthetic': OfflineJobHistory, 'model': ModelJobHistory}


def validate_read_request(request):
    if type(request) is not dict:raise ValueError('request must be an object')
    value=dict(request);write_id=value.pop('write_id',None)
    if write_id is not None and (not isinstance(write_id,str) or not HANDLE.fullmatch(write_id)):
        raise ValueError('invalid operation identifier')
    family=value.pop('family',None)
    if 'family' in request and (type(family) is not str or family not in FAMILIES):
        raise ValueError('archive family must be synthetic or model')
    if value=={'operation':'list'}:
        if family is not None:value['family']=family
        return value
    if value.keys()!={'operation','snapshot_id','expected_archive','expected_sha256'} or value['operation']!='load':
        raise ValueError('only explicit list and version-bound load are supported')
    for key,pattern in [('snapshot_id',HANDLE),('expected_archive',HASH),('expected_sha256',HASH)]:
        if not isinstance(value[key],str) or not pattern.fullmatch(value[key]):raise ValueError('invalid '+key)
    if family is not None:value['family']=family
    return value


def read_history(root, request):
    """Fresh read; reject a changed store/record since the displayed listing."""
    try:
        value=validate_read_request(request);store=FAMILIES[value.get('family','synthetic')](root)
        if value['operation']=='list':result=store.list()
        else:
            result=store.load(value['snapshot_id'],include_record=True)
            if (result['archive_identity']!=value['expected_archive'] or result['sha256']!=value['expected_sha256']):
                return dict(status='stale_selection',error='Archive or snapshot changed. Refresh and select again.')
        if 'family' in value:result['family']=value['family']
        return result
    except (OSError,ValueError,TypeError,RecursionError) as error:
        code=getattr(error,'status','missing' if isinstance(error,FileNotFoundError) else type(error).__name__)
        return dict(status='unavailable',error_code=code,error=str(error)[:1000])


class JobHistoryReadJob(HistoryJob):
    WORKER_NAME = 'aurora_job_history_reader.py'
    REQUEST_LIMIT = 4096

    def __init__(self, root, request, *, timeout=10):
        root=_root(str(root));request=validate_read_request(request)
        if type(timeout) not in (int,float) or not math.isfinite(timeout) or not .05<=timeout<=30:
            raise ValueError('timeout must be 0.05..30 seconds')
        super().__init__(root,request,timeout=timeout)


def read_history_background(root, request, cancel, *, timeout=10):
    """Run off Tk. Cancel/timeout closes only this read child's pipes/process."""
    if not isinstance(cancel,threading.Event):raise TypeError('cancel must be an Event')
    if cancel.is_set():return dict(status='cancelled',owned_resources_closed=True)
    job=JobHistoryReadJob(root,request,timeout=timeout)
    try:
        while True:
            if cancel.is_set():return job.cancel()
            result=job.poll()
            if result is not None:return result
            cancel.wait(.02)
    finally:
        if job.result is None:job.cancel('interrupted')


def main():
    if len(sys.argv)!=3 or sys.argv[1]!='--worker':
        raise SystemExit('This helper only accepts explicit read-worker requests.')
    try:
        raw=sys.stdin.buffer.read(4097)
        if len(raw)>4096:raise ValueError('request too large')
        request=json.loads(raw,object_pairs_hook=_unique_object)
        result=read_history(sys.argv[2],request)
        output=canonical(result)
        if len(output)>MAX_BYTES+65536:raise ValueError('result exceeds bound')
    except (ValueError,TypeError,RecursionError):output=canonical(dict(status='invalid_request'))
    sys.stdout.buffer.write(output);sys.stdout.buffer.flush()


if __name__=='__main__':main()
