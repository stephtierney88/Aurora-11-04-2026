"""Read just the object under an operator drop. The UIA element never leaves its MTA."""

from __future__ import annotations

import ctypes

from aurora_buddy_uia_reader import _ReaderPipe
from aurora_buddy_window_win32 import PickedClient

# The worker receives numeric geometry from a verified pick. It has no search,
# Invoke, input, text, value or name operation. Retain the original reference.
_OBJECT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try {
    $ticket = [Console]::ReadLine().Split(' ')
    if ($ticket.Length -ne 4) {exit 2}
    $owner, $window, $x, $y = [int[]]$ticket
    if ($owner -le 0 -or $window -eq 0) {exit 2}
    Add-Type -AssemblyName WindowsBase, UIAutomationTypes, UIAutomationClient, UIAutomationClientsideProviders
    # Initialize this MTA against the picked host before installing built-in providers.
    $root = [Windows.Automation.AutomationElement]::FromHandle([intptr]$window)
    if ($root.Current.ProcessId -ne $owner -or $root.Current.NativeWindowHandle -ne $window) {exit 3}
    [Windows.Automation.ClientSettings]::RegisterClientSideProviders(
        [UIAutomationClientsideProviders.UIAutomationClientSideProviders]::ClientSideProviderDescriptionTable)
    $walker = [Windows.Automation.TreeWalker]::RawViewWalker
    $cache = New-Object Windows.Automation.CacheRequest
    $cache.TreeScope = [Windows.Automation.TreeScope]::Element
    foreach ($property in 'ProcessId','NativeWindowHandle','ControlType','IsPassword',
                           'BoundingRectangle','RuntimeId','IsOffscreen') {
        $key = $property + 'Property'
        $cache.Add([Windows.Automation.AutomationElement]::$key)
    }
    function Box($rect) {
        if ($rect.IsEmpty -or $rect.Width -le 0 -or $rect.Height -le 0) {exit 4}
        $rect.Left, $rect.Top, $rect.Right, $rect.Bottom
    }
    function Hit([double]$a, [double]$b) {
        $at = [Windows.Point]::new($a, $b)
        $hit = [Windows.Automation.AutomationElement]::FromPoint($at)
        if ($null -eq $hit -or $hit.Current.ProcessId -ne $owner) {exit 5}
        return $hit
    }
    function SameHit([double]$a, [double]$b) {
        $hit = Hit $a $b
        for ($i=0; $i -lt 6 -and $null -ne $hit; ++$i) {
            if ([Windows.Automation.Automation]::Compare($hit,$selected)) {return $true}
            if ($hit.Current.ProcessId -ne $owner -or $hit.Current.NativeWindowHandle -eq $window) {break}
            $hit = $walker.GetParent($hit)
        }
        return $false
    }
    [Console]::WriteLine('ready')
    for ($n=1; $n -le 40000; ++$n) {
        $line = [Console]::ReadLine()
        if ($null -eq $line -or $line -ceq 'stop') {exit 0}
        if ($line -cne [string]$n) {exit 7}
        if ($n -eq 1) {
            $selected = Hit $x $y
            # A WPF button often reports the text or icon under the cursor.
            # Resolve its immediate action owner once, never search by label.
            if ($selected.Current.ControlType.Id -in 50006,50020) {
                $action = $walker.GetParent($selected,$cache)
                if ($null -ne $action -and $action.Cached.ProcessId -eq $owner -and
                    $action.Cached.ControlType.Id -in 50000,50002,50005,50011,50013,50019,50031) {
                    $selected = $action
                }
            }
            $runtime = $selected.GetRuntimeId()
        }
        $outer = $root.Current.BoundingRectangle
        $node = $selected.GetUpdatedCache($cache)
        $p = $node.Cached
        if ($p.ProcessId -ne $owner -or $p.IsOffscreen -or $p.IsPassword -or
            $p.NativeWindowHandle -eq $window -or
            ![Windows.Automation.Automation]::Compare($runtime,$node.GetRuntimeId())) {exit 8}
        $rect = $p.BoundingRectangle
        $bounds = @(Box $rect)
        # Bound the ancestry walk. Refuse clipped targets and reparenting,
        # including an object moving into a different window of the same app.
        $parent = $selected
        $chain = ''
        for ($i=0; $i -lt 24; ++$i) {
            $parent = $walker.GetParent($parent, $cache)
            if ($null -eq $parent -or $parent.Cached.ProcessId -ne $owner) {exit 9}
            if ([Windows.Automation.Automation]::Compare($parent,$root)) {break}
            $box = $parent.Cached.BoundingRectangle
            if ($parent.Cached.IsOffscreen -or $parent.Cached.IsPassword -or
                (!$box.IsEmpty -and !$box.Contains($rect))) {exit 10}
            $chain += '/' + ($parent.GetRuntimeId() -join ',')
        }
        if ($i -eq 24) {exit 11}
        if ($n -eq 1) {$original = $chain}
        if ($chain -cne $original) {exit 12}
        if ($n -eq 1 -and !$rect.Contains([double]$x,[double]$y)) {exit 13}
        $midX = $rect.Left + .5 * $rect.Width
        $midY = $rect.Top + .5 * $rect.Height
        # Native controls have an exact HWND and fresh Win32 hits on every
        # presentation. Testing an old point while that control moves
        # would incorrectly make a normal scroll look like a replacement.
        if ($p.NativeWindowHandle -ne 0) {
            if ($n -eq 1) {
                $native = [Windows.Automation.AutomationElement]::FromHandle([intptr]$p.NativeWindowHandle)
                if (![Windows.Automation.Automation]::Compare($native,$selected)) {exit 6}
            }
        } elseif (!(SameHit $midX $midY)) {
            if ($n -eq 1 -or $rect.Equals($selected.Current.BoundingRectangle)) {exit 6}
            [Console]::WriteLine(('{"seq":' + $n + ',"moving":true}'))
            continue
        }
        $after = $root.Current.BoundingRectangle
        if (!$outer.Equals($after)) {
            # The client moved between reads. No new geometry or lease.
            [Console]::WriteLine(('{"seq":' + $n + ',"moving":true}'))
            continue
        }
        $data = [pscustomobject]@{
            seq=$n; pid=$owner; root=$window; frame=@(Box $outer);
            handle=$p.NativeWindowHandle; role=$p.ControlType.Id; runtime=@($runtime); bounds=$bounds
        }
        [Console]::WriteLine((ConvertTo-Json -InputObject $data -Depth 4 -Compress))
    }
} catch {exit 14}
"""


class ObjectReader(_ReaderPipe):
    """A single retained accessibility object on one operator-picked Windows client."""

    script = _OBJECT
    limit = 40000

    def __init__(self, picked, point, *, clock):
        if type(picked) is not PickedClient or picked.child or not picked.leaf:
            raise ValueError("Drag to an object within a visible client.")
        x, y = point
        if type(x) is not int or type(y) is not int or not picked.exposed(x, y):
            raise ValueError("Keep the object exposed during selection.")
        self._start(f"{picked.pid} {ctypes.c_int32(picked.top).value} {x} {y}", clock)
