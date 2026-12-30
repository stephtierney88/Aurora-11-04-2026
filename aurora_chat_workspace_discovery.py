"""Bounded operator observations on the selected direct service; no model grants."""
from concurrent.futures import ThreadPoolExecutor,TimeoutError
from copy import deepcopy
import hashlib
import os
import stat
from pathlib import Path
import threading
import time

from aurora_direct_contract import _relative
from aurora_direct_files import (retain_direct_directory,checked_directory_identity,discover_direct_revision,
                                 MAX_SOURCE_BYTES,ScopedChecks,chain_checks)
from aurora_execution_history import canonical

ANCHOR_SCHEMA='aurora.workspace-observation-anchor.v1'
MAX_ENTRIES=128


def relative_path(value, *, directory=False):
    return '/'.join(_relative(value,cwd=directory)) or '.'


def checked_paths(paths):
    if type(paths) is not list or not 1<=len(paths)<=16:raise ValueError('Choose1..16 files.')
    result=[relative_path(p) for p in paths]
    if len(set(p.casefold() for p in result))!=len(result):raise ValueError('Repeated Windows file path.')
    return result


def checked_anchor(value):
    if type(value) is not dict or set(value)!={'schema','scope','session_id','service_id','binding_sha256','workspace_root','workspace_identity','receipt_identity'}:
        raise ValueError('Exact workspace observation anchor required.')
    if value['schema']!=ANCHOR_SCHEMA:raise ValueError('Unknown workspace observation anchor.')
    from aurora_chat_workspace_policy import _scope,_digest
    from aurora_agent_manifest import _root
    from aurora_worker_admission import identifier
    _scope(value['scope']);_digest(value['binding_sha256']);_root(value['workspace_root'])
    identifier(value['session_id'],'session');identifier(value['service_id'],'service')
    checked_directory_identity(value['workspace_identity']);checked_directory_identity(value['receipt_identity'])
    return deepcopy(value)


def _browse(binding,anchor,directory,check):
    root=Path(binding['workspace_root']);target=root if directory=='.' else root.joinpath(*directory.split('/'))
    with retain_direct_directory(target,check=check) as lease:
        before=target.stat();entries=[];limited=False
        with os.scandir(target) as iterator:
            for index,entry in enumerate(iterator):
                check()
                if index>=MAX_ENTRIES:limited=True;break
                path=entry.name if directory=='.' else directory+'/'+entry.name
                try:relative_path(path)
                except ValueError:continue
                # DirEntry's Windows cached stat may omit nlink (reporting zero).
                # Fresh non-following metadata distinguishes ordinary files/links.
                info=os.stat(entry.path,follow_symlinks=False)
                blocked=bool(getattr(info,'st_file_attributes',0)&0x400) or stat.S_ISLNK(info.st_mode)
                is_dir=stat.S_ISDIR(info.st_mode)
                if not is_dir and (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1):blocked=True
                entries.append(dict(path=path,name=entry.name,kind='blocked' if blocked else 'folder' if is_dir else 'file',source_bytes=None if is_dir else info.st_size))
        lease.verify();after=target.stat();check()
        if (before.st_dev,before.st_ino,before.st_mtime_ns)!=(after.st_dev,after.st_ino,after.st_mtime_ns):raise ValueError('Directory changed during listing; inspect again explicitly.')
    return dict(anchor=anchor,directory=directory,entries=[] if limited else sorted(entries,key=lambda e:e['path'].casefold()),
                file_contents_read=False,recursive=False,listing_complete=not limited,
                reason='directory_entry_limit' if limited else None)


def observe_workspace(service,operation,arguments,token,*,association,scope,session_id,service_control):
    """Same executor/owner/slot as direct work. Blocking OS calls drain conservatively."""
    if operation not in ('browse_workspace','discover_workspace'):raise ValueError('Unknown workspace observation.')
    expected=arguments['anchor'];expected=checked_anchor(expected) if expected is not None else None
    if operation=='discover_workspace':
        if expected is None:raise ValueError('Browse the selected workspace first.')
        paths=checked_paths(arguments['paths'])
    else:directory=relative_path(arguments['directory'],directory=True)
    with service.lock:
        service._available();token.check();binding=deepcopy(service.binding);service_id=service.service_id
        if binding['mode']!='explicit' or 'read_file' not in binding['capabilities']:raise ValueError('Select a direct file-read policy.')
        service.cancel=threading.Event();cancel=service.cancel;ticket=object();service.active_call=ticket
    deadline=time.monotonic()+min(30,binding['limits']['timeout_seconds'])
    binding_hash=hashlib.sha256(canonical(binding)).hexdigest()
    def service_check():
        token.check()
        if cancel.is_set() or time.monotonic()>=deadline:raise ValueError('Workspace observation cancelled or timed out.')
        with service.lock:
            if (service.closed or service.pid!=os.getpid() or service.service_id!=service_id or canonical(service.binding)!=canonical(binding)
                    or hashlib.sha256(service.raw).hexdigest()!=binding_hash):raise ValueError('Direct observation owner changed.')
            if service.owner is not None and (not service.owner.summary()['accepting'] or service.commands.routes.binding(binding['agent_id'])!=binding):
                raise ValueError('Direct owner/route is unavailable.')
    check=chain_checks(service_check,association)
    def dispatch():
        check()
        with retain_direct_directory(service.directory,expected_identity=expected['receipt_identity'] if expected else None,check=check) as receipts:
            with retain_direct_directory(binding['workspace_root'],expected_identity=expected['workspace_identity'] if expected else None,check=check) as workspace:
                anchor=dict(schema=ANCHOR_SCHEMA,scope=deepcopy(scope),session_id=session_id,service_id=service_id,binding_sha256=binding_hash,
                    workspace_root=binding['workspace_root'],workspace_identity=workspace.identity(),receipt_identity=receipts.identity())
                if expected is not None and canonical(expected)!=canonical(anchor):raise ValueError('Workspace scope or root selection changed.')
                check()
                with service.lock:
                    if service.closed or cancel.is_set():raise ValueError('Observation cancelled before owner acquisition.')
                    service._open()
                if operation=='browse_workspace':result=_browse(binding,anchor,directory,check)
                else:
                    remaining=MAX_SOURCE_BYTES;observed=[]
                    for path in paths:
                        check();value=discover_direct_revision(binding,path,current_binding=lambda:service.raw,check=check,
                            expected_workspace_identity=workspace.identity(),byte_budget=remaining)
                        remaining-=value['verified_bytes'];observed.append(dict(path=path,**value))
                    result=dict(anchor=anchor,observations=observed,verified_bytes=MAX_SOURCE_BYTES-remaining,
                        byte_budget=MAX_SOURCE_BYTES,file_contents_read=True,file_contents_returned=False,source_freshness='observed_then_rechecked_at_use')
                workspace.verify();receipts.verify();check();return dict(result,scope=deepcopy(scope),runtime_activation=False,replay_attempted=False)
    future=None
    try:
        check()
        with service.lock:
            if service.closed or cancel.is_set():raise ValueError('Observation cancelled before submission.')
            if service.executor is None:service.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='aurora-direct-runtime')
            service.future=service.executor.submit(dispatch);future=service.future
        while not future.done():
            check();service_control()
            try:future.result(timeout=.025)
            except TimeoutError:pass
        result=future.result();check()
        with service.lock:
            if service.active_call is not ticket:raise ValueError('Workspace observation owner retired.')
        return result
    except BaseException:
        cancel.set()
        if future is not None:
            try:future.result(timeout=3)
            except Exception:pass
        raise
    finally:
        with service.lock:
            if service.active_call is ticket:service.active_call=None


def execute_observation(runtime,catalog,chat_id,operation,arguments,*,check):
    catalog.require_ordinary(chat_id)
    from aurora_chat_workspace_runtime import _selected_service,_disjoint_catalog
    service=_selected_service(runtime);session=runtime.COMMAND_LOG_SESSION_ID
    with catalog._lock:catalog.open_inputs(chat_id);scope=dict(catalog_id=catalog._marker['catalog_id'],chat_id=chat_id)
    def owner():
        check()
        if runtime.DIRECT_TOOLS is not service or runtime.COMMAND_LOG_SESSION_ID!=session:raise ValueError('Workspace controller changed.')
        if not runtime.is_operator_authorized():raise ValueError('Operator authorization required.')
        runtime.require_runtime_setting_unlocked('execution','Workspace observation')
        _disjoint_catalog(catalog,service)
    def current():
        owner()
        with catalog._lock:catalog.open_inputs(chat_id)
    current()
    # A directory browse can descend into a different subtree. Keep every browse
    # component on the full callback. A digest walk is rooted at the selected workspace.
    association=ScopedChecks(current,owner) if operation=='discover_workspace' else current
    return service.observe_workspace(operation,arguments,runtime.COMMAND_WORK.current(),association=association,scope=scope,session_id=session,
        service_control=runtime.service_runtime_control_during_model_wait)
