"""Bounded preview/write work on RuntimeDirectTools' one existing slot and journal."""
from concurrent.futures import ThreadPoolExecutor,TimeoutError
from contextlib import ExitStack
from copy import deepcopy
import hashlib
import json
import os
import threading
import time

from aurora_direct_contract import prepare_direct_request
from aurora_direct_files import retain_direct_directory,_read_direct_file,DirectReadError
from aurora_runtime_work import WorkCancelled
from aurora_direct_write_guard import DirectWriteGuard,target_key,write_blockers
from aurora_execution_history import canonical


def inspect_record(service,selection,candidate):
    """Exact shared journal snapshot; no target read, write, retry or owner repair."""
    from aurora_worker_admission_owner import validate_worker_journal
    with service.lock:
        if service.closed or os.getpid()!=service.pid:raise ValueError('Selected live service required.')
        if canonical(service.binding)!=canonical(selection['direct_binding']) or str(service.directory)!=selection['receipt_root']:
            raise ValueError('Select the exact direct policy/receipt root before inspection.')
    with retain_direct_directory(service.directory,expected_identity=selection['receipt_identity']):
        with service.lock:
            busy=service.active_call is not None or service.future is not None and not service.future.done()
            if service.owner is None:
                service._available();service._open()
            # A terminal row may be durable despite lost acknowledgement. Reload only
            # under the retained existing owner/gate; this does not clear its fault.
            if not busy:
                validate_worker_journal(service.directory,allow_direct=True)
                service.commands.routes.journal.reload()
            record=service.commands.inspect(candidate['application_id'])['record']
    return record


def run_scoped_edit(service,raw,token,*,selection,target_identity,source_bytes,check_association,
                    service_control=lambda:None,write=False,before_dispatch=None):
    """Preview has no reservation; Apply uses only the existing direct reservation path."""
    if type(write) is not bool or type(source_bytes) is not int or not 0<=source_bytes<=8192:
        raise ValueError('Bounded typed edit operation required.')
    plan=prepare_direct_request(raw,binding_raw=service.raw);value=json.loads(plan.wire)
    if value['request']['operation']!='write_file' or value['request']['payload']['expected_sha256']=='absent':
        raise ValueError('Existing-file replacement only.')
    key=target_key(plan,selection['workspace_identity'],target_identity)
    deadline=time.monotonic()+min(30,service.binding['limits']['timeout_seconds'])
    def current():
        token.check()
        if cancel.is_set():raise WorkCancelled('Scoped edit cancelled.')
        if time.monotonic()>=deadline:raise DirectReadError('timeout')
        with service.lock:
            if (service.closed or os.getpid()!=service.pid or service.service_id!=selection['direct_service_id']
                    or hashlib.sha256(service.raw).hexdigest()!=selection['direct_binding_sha256']
                    or canonical(service.binding)!=canonical(selection['direct_binding'])
                    or write and (not service.disk_only or service.commands is not None and not service.commands.disk_only_writes)):
                raise ValueError('Current scoped edit owner/policy changed.')
        if check_association() is not None:raise ValueError('Invalid current application check.')
    with service.lock:
        service._available();token.check()
        if write and (not service.disk_only or not callable(before_dispatch)):raise ValueError('Effective explicit disk-only policy and application publisher required.')
        cancel=threading.Event();service.cancel=cancel;ticket=object();service.active_call=ticket
    future=None
    def work():
        current()
        with ExitStack() as leases:
            leases.enter_context(retain_direct_directory(service.directory,expected_identity=selection['receipt_identity'],check=current))
            leases.enter_context(retain_direct_directory(service.binding['workspace_root'],expected_identity=selection['workspace_identity'],check=current))
            with service.lock:
                if service.closed or cancel.is_set():raise ValueError('Edit owner closed before acquisition.')
                service._open()
            current()
            if write:
                guard=DirectWriteGuard(canonical(key),hashlib.sha256(plan.wire).hexdigest(),current,before_dispatch)
                preview=service.commands.preview(raw)
                result=service.commands.execute(raw,expected_review=preview['review_sha256'],cancel=cancel,write_guard=guard)
                current();return result
            with service.commands.routes._lock:
                service.commands.routes._available()
                write_blockers(service.commands.routes.journal,key,request_id=value['request']['request_id'])
            pieces=[];offset=0
            while offset<source_bytes or not pieces:
                current();request=deepcopy(value['request']);request['operation']='read_file'
                request['payload']=dict(path=value['request']['payload']['path'],expected_sha256=value['request']['payload']['expected_sha256'],
                    offset=offset,limit=min(service.binding['limits']['max_read_bytes'],max(1,source_bytes-offset)))
                read_plan=prepare_direct_request(canonical(request),binding_raw=service.raw)
                result=_read_direct_file(read_plan,current_binding=lambda:service.raw,check=current,
                    expected_workspace_identity=selection['workspace_identity'],source_bound=8192)
                observed=json.loads(result.observation)
                if ({k:observed[k] for k in ('volume_serial','file_id')}!=target_identity or observed['source_bytes']!=source_bytes):
                    raise ValueError('Selected target identity or size changed; no preview permission.')
                pieces.append(result.content);offset+=len(result.content)
                if not source_bytes:break
                if not result.content:raise ValueError('Incomplete preview read.')
            content=b''.join(pieces)
            if hashlib.sha256(content).hexdigest()!=value['request']['payload']['expected_sha256']:raise ValueError('Preview revision changed.')
            current();return dict(before=content.decode('utf-8'),key=key)
    try:
        current()
        with service.lock:
            if service.executor is None:service.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='aurora-direct-runtime')
            service.future=service.executor.submit(work);future=service.future
        while not future.done():
            current();service_control()
            try:future.result(timeout=.025)
            except TimeoutError:pass
        result=future.result();current();return result
    except BaseException:
        cancel.set()
        if future is not None:
            try:future.result(timeout=3)
            except Exception:pass
        raise
    finally:
        with service.lock:
            if service.active_call is ticket:service.active_call=None
