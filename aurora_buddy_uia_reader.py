"""A bounded, read-only Windows UI Automation client on a private child pipe."""

from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
import json
import os
from pathlib import Path
import subprocess
import time

from aurora_buddy_targets import TargetLost
from aurora_buddy_win32 import ButtonSurface
from aurora_worker_job import WindowsWorkerJob

# Fixed code, no interpolation. The pipe carries our PID and canvas handle once,
# then only increasing sample numbers. UIA never starts at the desktop root.
_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try {
    $ticket = [Console]::ReadLine().Split(' ')
    if ($ticket.Length -ne 2) {exit 2}
    $owner = [int]$ticket[0]
    $canvas = [int]$ticket[1]
    if ($owner -le 0 -or $canvas -eq 0) {exit 2}
    Add-Type -AssemblyName UIAutomationTypes
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationClientsideProviders
    $root = [Windows.Automation.AutomationElement]::FromHandle([intptr]$canvas)
    if ($root.Current.ProcessId -ne $owner -or $root.Current.NativeWindowHandle -ne $canvas) {exit 3}
    # Warm the framework first. Some hosts otherwise return generic panes
    # for native BUTTON controls. Never substitute a class name for the role.
    [Windows.Automation.ClientSettings]::RegisterClientSideProviders(
        [UIAutomationClientsideProviders.UIAutomationClientSideProviders]::ClientSideProviderDescriptionTable)
    $cache = New-Object Windows.Automation.CacheRequest
    $cache.TreeScope = [Windows.Automation.TreeScope]::Element
    foreach ($property in 'ProcessId','NativeWindowHandle','Name','ControlType','AutomationId',
                          'BoundingRectangle','RuntimeId','IsOffscreen') {
        $key = $property + 'Property'
        $cache.Add([Windows.Automation.AutomationElement]::$key)
    }
    function Bounds($p) {
        $v = $p.BoundingRectangle
        if (!$v.IsEmpty -and $v.Width -gt 0 -and $v.Height -gt 0) {
            $v.Left, $v.Top, $v.Right, $v.Bottom
        }
    }
    function Sample([int]$serial) {
        $hostInfo = $root.GetUpdatedCache($cache).Cached
        if ($hostInfo.ProcessId -ne $owner -or $hostInfo.NativeWindowHandle -ne $canvas) {exit 4}
        $token = $cache.Activate()
        try {
            $items = $root.FindAll([Windows.Automation.TreeScope]::Children,
                                   [Windows.Automation.Condition]::TrueCondition)
        } finally { $token.Dispose() }
        if ($items.Count -gt 8) {exit 5}
        $rows = foreach ($node in $items) {
            $p = $node.Cached
            if ($p.ProcessId -ne $owner) {exit 6}
            if ($p.ControlType.Id -ne [Windows.Automation.ControlType]::Button.Id) {continue}
            $name = $p.Name
            if ($name -cnotin 'Review','Preview') {continue}
            [pscustomobject]@{name=$name; id=$p.AutomationId; role=$p.ControlType.Id;
                handle=$p.NativeWindowHandle; pid=$p.ProcessId; bounds=@(Bounds $p);
                runtime=($node.GetCachedPropertyValue([Windows.Automation.AutomationElement]::RuntimeIdProperty) -join '.'); offscreen=$p.IsOffscreen}
        }
        [pscustomobject]@{seq=$serial; pid=$owner; canvas=$canvas;
            bounds=@(Bounds $hostInfo); runtime=($root.GetRuntimeId() -join '.');
            items=@($rows | Where-Object { $null -ne $_ })}
    }
    $null = Sample 0
    [Console]::WriteLine('ready')
    for ($n=1; $n -le 4096; $n++) {
        $line = [Console]::ReadLine()
        if ($null -eq $line -or $line -ceq 'stop') {exit 0}
        if ($line -cne [string]$n) {exit 7}
        $data = Sample $n
        [Console]::WriteLine((ConvertTo-Json -InputObject $data -Depth 5 -Compress))
    }
} catch {exit 8}
"""


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate reader field.")
    return result


class _ReaderPipe:
    """Bounded one-request pipe. Subclasses own separate fixed scripts and selection checks."""

    limit = 4096

    def _start(self, ticket, clock):
        import msvcrt

        self.clock = clock
        self.ready = self.closed = False
        self.pending = None
        self.serial = 0
        self.job = None
        self.buffer = bytearray()
        self.peek = ctypes.WinDLL("kernel32", use_last_error=True).PeekNamedPipe
        self.peek.argtypes = [
            wt.HANDLE,
            wt.LPVOID,
            wt.DWORD,
            wt.LPVOID,
            ctypes.POINTER(wt.DWORD),
            wt.LPVOID,
        ]
        self.peek.restype = wt.BOOL
        shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in (
                "SYSTEMROOT",
                "WINDIR",
                "TEMP",
                "TMP",
                "PROGRAMFILES",
                "PROGRAMFILES(X86)",
                "USERPROFILE",
                "APPDATA",
                "LOCALAPPDATA",
                "SYSTEMDRIVE",
                "PROCESSOR_ARCHITECTURE",
            )
        }
        self.process = subprocess.Popen(
            [str(shell), "-NoLogo", "-NoProfile", "-NonInteractive", "-MTA", "-Command", self.script],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            cwd=shell.parent,
            bufsize=0,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            self.job = WindowsWorkerJob(self.process)
            self.pipe = msvcrt.get_osfhandle(self.process.stdout.fileno())
            self.deadline = clock() + 6.0
            self._send(ticket)
        except BaseException:
            self.close()
            raise

    def _send(self, text):
        data = (text + "\n").encode("ascii")
        if self.process.stdin.write(data) != len(data):
            raise TargetLost("The accessibility request was interrupted.")

    def request(self):
        if self.closed or not self.ready or self.pending is not None or self.serial >= self.limit:
            raise TargetLost("The reader cannot accept another request.")
        self.serial += 1
        self.pending = self.clock()
        self.deadline = self.pending + 0.5
        self._send(str(self.serial))

    def poll(self):
        """Drain only available bytes. An unsolicited, late or repeated reply ends the session."""
        if self.closed or self.process.poll() is not None:
            raise TargetLost("The Windows accessibility reader stopped.")
        if (not self.ready or self.pending is not None) and self.clock() >= self.deadline:
            raise TargetLost("Windows accessibility data timed out.")
        available = wt.DWORD()
        if not self.peek(self.pipe, None, 0, None, ctypes.byref(available), None):
            raise TargetLost("The reader pipe closed.")
        if not available.value:
            return None
        if self.ready and self.pending is None or len(self.buffer) + available.value > 8192:
            raise TargetLost("Unexpected Windows accessibility data.")
        chunk = self.process.stdout.read(available.value)
        if not chunk:
            raise TargetLost("The reader disconnected.")
        self.buffer.extend(chunk)
        if b"\n" not in self.buffer:
            return None
        line, _, extra = self.buffer.partition(b"\n")
        self.buffer.clear()
        if extra:
            raise TargetLost("Repeated Windows accessibility data.")
        if not self.ready:
            if line.rstrip(b"\r") != b"ready":
                raise TargetLost("Windows accessibility initialization failed.")
            self.ready = True
            return None
        data = json.loads(line, object_pairs_hook=_unique)
        if type(data) is not dict or type(data.get("seq")) is not int or data["seq"] != self.serial:
            raise TargetLost("Out-of-order Windows accessibility data.")
        stamp = self.pending
        self.pending = None
        return stamp, data

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            if self.process.poll() is None and self.ready and self.pending is None:
                try:
                    self._send("stop")
                    self.process.wait(timeout=0.15)
                except (OSError, subprocess.TimeoutExpired, TargetLost):
                    pass
        finally:
            if self.job:
                self.job.close()
            elif self.process.poll() is None:
                self.process.terminate()
            self.process.stdin.close()
            self.process.stdout.close()
            self.process.wait(timeout=2)


class AccessibilityReader(_ReaderPipe):
    """ST3 stays restricted to the owned practice canvas."""

    script = _SCRIPT

    def __init__(self, surface, *, clock=time.perf_counter):
        if os.name != "nt":
            raise RuntimeError("This practice requires Windows.")
        if type(surface) is not ButtonSurface or surface.listener is None:
            raise ValueError("Select an owned accessibility practice surface.")
        surface._check()
        self._start(f"{os.getpid()} {ctypes.c_int32(surface.parent).value}", clock)
