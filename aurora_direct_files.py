"""DE1a bounded disk reads, not a runtime command, sandbox or admission owner.

Explicit caller-owned binding/cancellation checks are required. Reads use one
ordinary local NTFS handle; no writes, retries, subprocesses or native input.
Publication still needs the existing shared owner/journal's final recheck.
"""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import time

from aurora_direct_contract import _canonical, parse_direct_binding
from aurora_agent_manifest import _root
from aurora_direct_evidence import _prepared, direct_evidence_identity

MAX_SOURCE_BYTES = 16 * 1024 * 1024
READ_BLOCK_BYTES = 64 * 1024


class DirectReadError(ValueError):
    """No verified result is available; callers must not invent completion."""

    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


@dataclass(frozen=True)
class DirectFileRead:
    """Exact bounded bytes separate from metadata; neither is a durable receipt."""
    content: bytes = field(repr=False)
    evidence: bytes
    observation: bytes


def checked_directory_identity(value):
    """Freeze an exact Win32 volume/file identity; stat inode pairs are not this schema."""
    if type(value) is not dict or set(value)!={'volume_serial','file_id'}:
        raise ValueError('Exact directory volume_serial and file_id required.')
    volume=value['volume_serial'];file_id=value['file_id']
    if type(volume) is not int or not 0<=volume<2**32 or type(file_id) is not int or not 1<=file_id<2**64:
        raise ValueError('Invalid directory identity.')
    return dict(volume_serial=volume,file_id=file_id)


@dataclass(frozen=True)
class ScopedChecks:
    """Host callbacks. Ordinary calls always perform the full association check.

    Only traversal strictly ABOVE a selected root may use the ancestor probe.
    It still checks cancellation, permissions, deadline and current service.
    Each root and all source, mutation and output boundaries use full checks.
    Neither hook is supplied by an input, a proposal or a persisted request.
    """
    current: object = field(repr=False)
    ancestor: object = field(repr=False)

    def __post_init__(self):
        if not callable(self.current) or not callable(self.ancestor):
            raise TypeError('Trusted owner and ancestor checks required.')

    def __call__(self):
        return self.current()


def chain_checks(local, association):
    """Keep local service/route checks on both paths. Release their locks first."""
    def with_local(probe):
        def check():
            if local() is not None or probe() is not None:raise ValueError('Invalid scoped association check.')
        return check
    if type(association) is ScopedChecks:
        return ScopedChecks(with_local(association.current),with_local(association.ancestor))
    return with_local(association)


def directory_probe(check, path, workspace):
    """Plain callbacks retain their original per-component behavior."""
    if type(check) is ScopedChecks and workspace is not None and path in workspace.parents:
        return check.ancestor
    return check


@dataclass(frozen=True)
class DirectReadGuard:
    """Trusted in-process hook only; never part of a model request or direct schema."""
    workspace_volume: int
    workspace_file_id: int
    check: object = field(repr=False)

    def __post_init__(self):
        checked_directory_identity(self.workspace_identity())
        if not callable(self.check):raise TypeError('Trusted association check required.')

    def workspace_identity(self):
        return dict(volume_serial=self.workspace_volume,file_id=self.workspace_file_id)


@dataclass(frozen=True)
class RetainedDirectory:
    """Metadata lease valid only inside retain_direct_directory's context."""
    volume_serial: int
    file_id: int
    verify: object = field(repr=False)

    def identity(self):return dict(volume_serial=self.volume_serial,file_id=self.file_id)


@contextmanager
def retain_direct_directory(path, *, expected_identity=None, check=lambda:None):
    """Retain ordinary local NTFS ancestor/root handles without listing contents.

    A trusted caller may provide a cheaper cancellation and ownership probe for
    *ancestor metadata only*. Always run the full check at entry and at the
    selected root in every walk, including revalidation and release. Existing
    callers still get their full callback for every component by default.
    """
    root=_root(str(path));expected=checked_directory_identity(expected_identity) if expected_identity is not None else None
    if not callable(check):raise TypeError('Trusted cancellation/owner check required.')
    def guard(node=root):
        if directory_probe(check,node,root)() is not None:raise DirectReadError('invalid_owner_check')
    guard();api=_WindowsFiles();api.local_volume(root.anchor)
    active=True
    try:
        with ExitStack() as owned:
            nodes=[]
            for current in (*reversed(root.parents),root):
                guard(current);handle=api.open_directory_lease(current);owned.callback(api.close,handle)
                info=api.inspect(handle,current,True)
                if nodes and info['volume']!=nodes[0][2]['volume']:raise DirectReadError('volume_changed')
                nodes.append((handle,current,info))
            identity=dict(volume_serial=nodes[-1][2]['volume'],file_id=nodes[-1][2]['file_id'])
            if expected is not None and identity!=expected:raise DirectReadError('directory_identity_changed')
            def verify():
                if not active:raise DirectReadError('directory_lease_closed')
                for handle,current,info in nodes:
                    guard(current);now=api.inspect(handle,current,True)
                    if any(now[k]!=info[k] for k in ('volume','file_id','attributes')):raise DirectReadError('directory_identity_changed')
            verify()
            yield RetainedDirectory(identity['volume_serial'],identity['file_id'],verify)
            verify()
    finally:active=False


def inspect_direct_directory(path, *, check=lambda:None):
    """Observe an existing directory identity, without selecting or authorizing it."""
    with retain_direct_directory(path,check=check) as retained:return retained.identity()


class _WindowsFiles:
    """Small synchronous Win32 reader; OS errors fail closed without fallback."""

    def __init__(self):
        if os.name != 'nt':
            raise DirectReadError('platform_unsupported')
        import ctypes as c
        from ctypes import wintypes as w
        self.c, self.w = c, w
        class Information(c.Structure):
            _fields_ = [('attributes', w.DWORD), ('created', w.FILETIME),
                        ('accessed', w.FILETIME), ('written', w.FILETIME),
                        ('volume', w.DWORD), ('size_high', w.DWORD),
                        ('size_low', w.DWORD), ('links', w.DWORD),
                        ('index_high', w.DWORD), ('index_low', w.DWORD)]
        self.Information = Information
        self.api = c.WinDLL('kernel32', use_last_error=True)
        signatures = {
            'CreateFileW': ([w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE], w.HANDLE),
            'CloseHandle': ([w.HANDLE], w.BOOL),
            'GetFileType': ([w.HANDLE], w.DWORD),
            'GetFileInformationByHandle': ([w.HANDLE, c.POINTER(Information)], w.BOOL),
            'GetFinalPathNameByHandleW': ([w.HANDLE, w.LPWSTR, w.DWORD, w.DWORD], w.DWORD),
            'GetDriveTypeW': ([w.LPCWSTR], w.UINT),
            'GetVolumeInformationW': ([w.LPCWSTR, w.LPWSTR, w.DWORD, c.POINTER(w.DWORD),
                                      c.POINTER(w.DWORD), c.POINTER(w.DWORD), w.LPWSTR, w.DWORD], w.BOOL),
            'ReadFile': ([w.HANDLE, w.LPVOID, w.DWORD, c.POINTER(w.DWORD), w.LPVOID], w.BOOL),
        }
        for name, (args, result) in signatures.items():
            func = getattr(self.api, name)
            func.argtypes, func.restype = args, result

    def local_volume(self, anchor):
        if self.api.GetDriveTypeW(anchor) not in (3, 6):
            raise DirectReadError('local_volume_required')
        filesystem = self.c.create_unicode_buffer(32)
        if not self.api.GetVolumeInformationW(anchor, None, 0, None, None, None, filesystem, 32):
            raise self.c.WinError(self.c.get_last_error())
        if filesystem.value != 'NTFS':
            raise DirectReadError('filesystem_unsupported')

    def open(self, path, directory):
        # Read sharing only: reject normal concurrent writers/replacements.
        # Reparse point itself is opened; it is never accepted as an ordinary node.
        handle = self.api.CreateFileW(str(path), 0x80 if directory else 0x80000000,
                                     1, None, 3, 0x02200000, None)
        if handle == self.c.c_void_p(-1).value:
            raise self.c.WinError(self.c.get_last_error())
        return handle

    def close(self, handle):
        if not self.api.CloseHandle(handle):
            raise self.c.WinError(self.c.get_last_error())

    def open_directory_lease(self,path):
        # Include FILE_LIST_DIRECTORY as well as attributes so sharing rules
        # protect against normal rename/delete. No directory enumeration occurs.
        handle=self.api.CreateFileW(str(path),0x81,1,None,3,0x02200000,None)
        if handle==self.c.c_void_p(-1).value:raise self.c.WinError(self.c.get_last_error())
        return handle

    def inspect(self, handle, path, directory, *, allow_hard_links=False):
        info = self.Information()
        if not self.api.GetFileInformationByHandle(handle, self.c.byref(info)):
            raise self.c.WinError(self.c.get_last_error())
        if self.api.GetFileType(handle) != 1 or info.attributes & 0x400:
            raise DirectReadError('ordinary_disk_node_required')
        if bool(info.attributes & 0x10) != directory:
            raise DirectReadError('unexpected_node_type')
        if not directory and info.links != 1 and not allow_hard_links:
            raise DirectReadError('hard_link_rejected')
        name = self.c.create_unicode_buffer(32768)
        count = self.api.GetFinalPathNameByHandleW(handle, name, len(name), 0)
        if not count or count >= len(name):
            raise DirectReadError('handle_path_unavailable')
        expected = '\\\\?\\' + str(path)
        if os.path.normcase(name.value).rstrip('\\') != os.path.normcase(expected).rstrip('\\'):
            raise DirectReadError('handle_path_changed')
        return dict(volume=info.volume, file_id=(info.index_high << 32) | info.index_low,
                    size=(info.size_high << 32) | info.size_low, links=info.links,
                    attributes=info.attributes,
                    written=(info.written.dwHighDateTime << 32) | info.written.dwLowDateTime)

    def read(self, handle, count):
        buffer = self.c.create_string_buffer(count)
        received = self.w.DWORD()
        if not self.api.ReadFile(handle, buffer, count, self.c.byref(received), None):
            raise self.c.WinError(self.c.get_last_error())
        return buffer.raw[:received.value]


def read_direct_file(plan, *, current_binding, check, expected_workspace_identity=None):
    """Read a digest-bound excerpt with live caller/owner checks; no discovery mode."""
    return _read_direct_file(plan,current_binding=current_binding,check=check,expected_workspace_identity=expected_workspace_identity)


def discover_direct_revision(binding, path, *, current_binding, check, expected_workspace_identity, byte_budget):
    """Trusted operator-only revision observation; no content or execution receipt."""
    from aurora_direct_contract import prepare_direct_request,CORRELATION
    if type(byte_budget) is not int or not 0<=byte_budget<=MAX_SOURCE_BYTES:raise ValueError('Invalid discovery byte budget.')
    request=dict(schema='aurora.direct-request.v1',request_id='revision-observation',job_id='revision-observation',
        **{k:binding[k] for k in CORRELATION},binding_revision=binding['revision'],operation='read_file',
        payload=dict(path=path,expected_sha256='0'*64,offset=0,limit=1))
    plan=prepare_direct_request(_canonical(request),binding_raw=_canonical(binding))
    return _read_direct_file(plan,current_binding=current_binding,check=check,expected_workspace_identity=expected_workspace_identity,
                            revision_only=True,source_bound=byte_budget)


def _read_direct_file(plan, *, current_binding, check, expected_workspace_identity=None, revision_only=False, source_bound=MAX_SOURCE_BYTES):
    """Read a digest-bound range from disk with a caller's live owner checks.

    current_binding() returns operator binding JSON bytes; check() returns None
    or raises on cancellation/owner loss. Neither may be model-supplied. This is
    cooperative: a blocking filesystem call itself has no hard timeout. Sources
    over16 MiB reject before content reads. No result/prefix escapes on failure.
    """
    value = _prepared(plan)
    binding, request = value['binding'], value['request']
    expected=checked_directory_identity(expected_workspace_identity) if expected_workspace_identity is not None else None
    if request['operation'] != 'read_file':
        raise DirectReadError('read_only_adapter')
    if not callable(current_binding) or not callable(check):
        raise ValueError('Supply trusted current-binding and cancellation checks.')
    deadline = time.monotonic() + binding['limits']['timeout_seconds']

    workspace=Path(binding['workspace_root']) if expected is not None else None

    def guard(node=None):
        probe=check if node is None else directory_probe(check,node,workspace)
        if probe() is not None:
            raise DirectReadError('invalid_owner_check')
        if _canonical(parse_direct_binding(current_binding())) != _canonical(binding):
            raise DirectReadError('owner_or_policy_changed')
        if time.monotonic() >= deadline:
            raise DirectReadError('timeout')

    guard()
    target = Path(value['target'])
    api = _WindowsFiles()
    api.local_volume(target.anchor)
    payload = request['payload']
    # Retain ancestor handles until bytes, path identities and revision agree.
    with ExitStack() as owned:
        nodes = []
        for path in (*reversed(target.parents), target):
            guard(path)
            directory = path != target
            handle = api.open(path, directory)
            owned.callback(api.close, handle)
            initial = api.inspect(handle, path, directory)
            if expected is not None and path==Path(binding['workspace_root']):
                if dict(volume_serial=initial['volume'],file_id=initial['file_id'])!=expected:
                    raise DirectReadError('workspace_root_identity_changed')
            if nodes and initial['volume'] != nodes[0][3]['volume']:
                raise DirectReadError('volume_changed')
            nodes.append((handle, path, directory, initial))

        def verify_nodes():
            for handle, path, directory, initial in nodes:
                guard(path)
                observed = api.inspect(handle, path, directory)
                # Directory timestamps/size may change for unrelated siblings.
                fields = ('volume', 'file_id', 'attributes') if directory else initial.keys()
                if any(observed[k] != initial[k] for k in fields):
                    raise DirectReadError('source_changed')

        verify_nodes()
        handle, _, _, info = nodes[-1]
        size = info['size']
        if size > source_bound:
            raise DirectReadError('source_exceeds_verification_bound')
        digest = hashlib.sha256()
        excerpt = bytearray()
        offset, end = payload['offset'], payload['offset'] + payload['limit']
        position = 0
        while position < size:
            guard()
            chunk = api.read(handle, min(READ_BLOCK_BYTES, size - position))
            if not chunk:
                raise DirectReadError('source_changed')
            digest.update(chunk)
            left, right = max(offset, position), min(end, position + len(chunk))
            if left < right and not revision_only:
                excerpt.extend(chunk[left - position:right - position])
            position += len(chunk)
        guard()
        if api.read(handle, 1):
            raise DirectReadError('source_changed')
        verify_nodes()
        if not revision_only and digest.hexdigest() != payload['expected_sha256']:
            raise DirectReadError('source_revision_mismatch')
        guard()
        content = bytes(excerpt)
        evidence = dict(**direct_evidence_identity(plan), kind='file_read', output=None,
                        details=dict(target=value['target'], source_sha256=digest.hexdigest(),
                                     source_bytes=size, offset=offset, read_bytes=len(content),
                                     content_sha256=hashlib.sha256(content).hexdigest()))
        observation = dict(schema='aurora.direct-file-observation.v1',
                           volume_serial=info['volume'], file_id=info['file_id'],
                           source_bytes=size, verified_bytes=position, requested_limit=payload['limit'],
                           selected_bytes=len(content), source_bytes_omitted=size-len(content),
                           disk_revision_verified=True, unsaved_editor_state='unknown',
                           owner_publication_recheck_required=True, durable_completion=False)
    # ExitStack closes all handles even if one close fails; no completion on failure.
    guard()
    if revision_only:
        return dict(expected_sha256=digest.hexdigest(),source_bytes=size,verified_bytes=position,
                    volume_serial=info['volume'],file_id=info['file_id'],file_contents_returned=False)
    return DirectFileRead(content, _canonical(evidence), _canonical(observation))
