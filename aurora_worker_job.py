"""Windows ownership fence for one worker tree, not a security sandbox."""
import ctypes
from ctypes import wintypes
import os


class WindowsWorkerJob:
    """Kill only assigned processes on controller exit; no executable-name sweeps."""

    def __init__(self, process, *, name=None):
        if os.name != 'nt':
            raise RuntimeError('Browser fixture process cleanup is currently qualified on Windows only')
        size = ctypes.c_size_t

        class BasicLimits(ctypes.Structure):
            _fields_ = [('ProcessTime', ctypes.c_int64), ('JobTime', ctypes.c_int64),
                        ('Flags', wintypes.DWORD), ('MinWorking', size), ('MaxWorking', size),
                        ('ActiveLimit', wintypes.DWORD), ('Affinity', size),
                        ('Priority', wintypes.DWORD), ('Scheduling', wintypes.DWORD)]

        class IoCounters(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ('ReadOps', 'WriteOps', 'OtherOps', 'ReadBytes', 'WriteBytes', 'OtherBytes')]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [('Basic', BasicLimits), ('Io', IoCounters),
                        ('ProcessMemory', size), ('JobMemory', size), ('PeakProcess', size), ('PeakJob', size)]

        self.api = ctypes.WinDLL('kernel32', use_last_error=True)
        self.api.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        self.api.CreateJobObjectW.restype = wintypes.HANDLE
        self.api.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        self.api.SetInformationJobObject.restype = wintypes.BOOL
        self.api.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        self.api.AssignProcessToJobObject.restype = wintypes.BOOL
        self.api.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        self.api.TerminateJobObject.restype = wintypes.BOOL
        self.api.CloseHandle.argtypes = [wintypes.HANDLE]
        self.api.CloseHandle.restype = wintypes.BOOL
        ctypes.set_last_error(0)
        self.handle = self.api.CreateJobObjectW(None, name)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        if ctypes.get_last_error() == 183:  # Never adopt or terminate an existing named job.
            self.api.CloseHandle(self.handle)
            self.handle = None
            raise RuntimeError('Worker job name already exists')
        try:
            limits = ExtendedLimits()
            limits.Basic.Flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not self.api.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
                raise ctypes.WinError(ctypes.get_last_error())
            if not self.api.AssignProcessToJobObject(self.handle, wintypes.HANDLE(int(process._handle))):
                raise ctypes.WinError(ctypes.get_last_error())
        except Exception:
            self.close()
            raise

    def close(self):
        if self.handle:
            self.api.TerminateJobObject(self.handle, 1)
            self.api.CloseHandle(self.handle)
            self.handle = None


def named_job_active_processes(name):
    """Read-only recovery evidence; unavailable/access-denied is never zero."""
    if os.name != 'nt':
        raise RuntimeError('Worker recovery is qualified on Windows only')
    api = ctypes.WinDLL('kernel32', use_last_error=True)
    api.OpenJobObjectW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    api.OpenJobObjectW.restype = wintypes.HANDLE
    api.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
    api.QueryInformationJobObject.restype = wintypes.BOOL
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    api.CloseHandle.restype = wintypes.BOOL
    handle = api.OpenJobObjectW(4, False, name)  # JOB_OBJECT_QUERY, non-inheritable
    if not handle:
        error = ctypes.get_last_error()
        if error == 2: return 0  # Object no longer exists; no processes or handles remain.
        raise ctypes.WinError(error)
    class Accounting(ctypes.Structure):
        _fields_ = [(n, ctypes.c_int64) for n in ('User', 'Kernel', 'PeriodUser', 'PeriodKernel')] + [
            (n, wintypes.DWORD) for n in ('Faults', 'Total', 'Active', 'Terminated')]
    try:
        value = Accounting()
        if not api.QueryInformationJobObject(handle, 1, ctypes.byref(value), ctypes.sizeof(value), None):
            raise ctypes.WinError(ctypes.get_last_error())
        return value.Active
    finally:
        api.CloseHandle(handle)
