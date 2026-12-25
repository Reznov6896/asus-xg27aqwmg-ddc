# ddc-agent.ps1 - DDC/CI agent for the ASUS ROG Strix XG27AQWMG (and other DDC/CI monitors), for Home Assistant.
#
# Runs inside the logged-in Windows session (scheduled task "DDC-Agent", see install-agent.ps1): Windows gives no
# physical monitor handle to a service or an SSH session (session 0), so DDC/CI only works from the user session.
# Every 15 s it reads all codes listed in each monitor's capability string and writes state.json. The bridge
# (bridge/ddc_bridge.py) reads that file over SSH and drops commands as EMPTY files in commands\:
#
#   value  <seq>_<serial>_<code hex>_<decimal value>.cmd     e.g. 1764438000123_ABC123_10_55.cmd   (brightness 55)
#   bit    <seq>_<serial>_<code hex>_b<mask hex>_<0|1>.cmd   e.g. ..._FD_b2000_0.cmd
#   byte   <seq>_<serial>_<code hex>_H<0-255>.cmd / _L<0-255>.cmd   high / low byte of a two-byte code
#
# Safety: only codes in $WRITABLE can be written, every value is checked against the capability string (list of values,
# or 0..max read from the monitor), FC/FD are only written one bit at a time, turning FD bit 0x01 (VRR / Adaptive-Sync)
# ON is refused, and nothing here can flash firmware. Manufacturer codes (E0-FF, 5F) are only written to an ASUS
# monitor (EDID maker AUS) whose model is in -AllowedModels; any other monitor only gets standard MCCS codes. Kept ASCII on purpose: Windows PowerShell 5.1 reads a .ps1
# without BOM as ANSI.
#
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File ddc-agent.ps1 -Mode service [-DataDir <folder>]
#        ... -Mode once   (one reading printed as JSON on stdout, log lines on stderr; writes nothing, reads no command)
param(
  [string]$Mode = '',
  [string]$DataDir = (Join-Path $env:ProgramData 'ddc-agent'),
  [string[]]$AllowedModels = @('XG27AQWMG')   # ASUS models whose manufacturer codes were mapped (EDID model name contains it)
)
$ErrorActionPreference = 'Stop'
$AllowedModels = @($AllowedModels | ForEach-Object { $_ -split ',' } | Where-Object { $_ })   # -File passes "A,B" as one string
$AGENT_VERSION = 1
$CMD_DIR = Join-Path $DataDir 'commands'
$STATE_FILE = Join-Path $DataDir 'state.json'
$LOG_FILE = Join-Path $DataDir 'log.txt'
$PERIOD = 15           # s between two full readings (about 4-6 s for ~60 codes)
$ENUM_PERIOD = 60      # s between two monitor scans (a second monitor shows up on its own)
$COMMAND_MAX_AGE = 60  # s: an older command is dropped (queued just before the PC slept, it must not run on wake)
$QUIET_PAUSE = 10      # s without any read after a display mode change or a monitor that answered badly
# codes a command may write (everything else is read only); FC and FD only bit by bit
$WRITABLE = @(0x04, 0x08, 0x10, 0x12, 0x14, 0x16, 0x18, 0x1A, 0x59, 0x5A, 0x5B, 0x5C, 0x5D, 0x5E, 0x5F, 0x60, 0x62, 0x72, 0x87, 0x8A, 0x8D,
              0xCC, 0xD6, 0xDC, 0xE1, 0xE3, 0xE4, 0xE5, 0xE6, 0xE7, 0xE8, 0xE9, 0xEA, 0xEC, 0xED, 0xF2, 0xF8, 0xF9, 0xFC, 0xFD)
$BIT_ONLY = @(0xFC, 0xFD)              # ASUS switch fields: one bit at a time, never the whole value
$VENDOR_LOW = @(0x5F)                  # manufacturer codes below E0 (E0-FF are all manufacturer codes)
$WRITE_ONLY = @(0xE8, 0xEC)            # GamePlus position, reset picture mode: the monitor refuses to read them
# FD bit 0x01 = VRR / Adaptive-Sync. Toggling it renegotiates the video link. Turning it OFF is allowed, turning it back
# ON is refused.
$FORBIDDEN_ON_BITS = @{ 0xFD = 0x0001 }
$EXTRA_CODES = @(0xC0, 0xC5, 0xC8, 0xC9, 0xDF, 0xC6, 0xCA, 0xB6, 0xAC, 0xAE)   # read even if missing from the capability string

Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
public static class DdcNative {
  [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
  public struct PHYSICAL_MONITOR { public IntPtr h; [MarshalAs(UnmanagedType.ByValTStr, SizeConst=128)] public string desc; }
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int l, t, r, b; }
  [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
  public struct MONITORINFOEX { public int cbSize; public RECT rcMonitor; public RECT rcWork; public uint dwFlags; [MarshalAs(UnmanagedType.ByValTStr, SizeConst=32)] public string szDevice; }
  [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
  public struct DISPLAY_DEVICE { public int cb; [MarshalAs(UnmanagedType.ByValTStr, SizeConst=32)] public string DeviceName; [MarshalAs(UnmanagedType.ByValTStr, SizeConst=128)] public string DeviceString; public int StateFlags; [MarshalAs(UnmanagedType.ByValTStr, SizeConst=128)] public string DeviceID; [MarshalAs(UnmanagedType.ByValTStr, SizeConst=128)] public string DeviceKey; }
  [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
  public struct DEVMODE {
    [MarshalAs(UnmanagedType.ByValTStr, SizeConst=32)] public string dmDeviceName;
    public short dmSpecVersion; public short dmDriverVersion; public short dmSize; public short dmDriverExtra; public int dmFields;
    public int dmPositionX; public int dmPositionY; public int dmDisplayOrientation; public int dmDisplayFixedOutput;
    public short dmColor; public short dmDuplex; public short dmYResolution; public short dmTTOption; public short dmCollate;
    [MarshalAs(UnmanagedType.ByValTStr, SizeConst=32)] public string dmFormName;
    public short dmLogPixels; public int dmBitsPerPel; public int dmPelsWidth; public int dmPelsHeight; public int dmDisplayFlags; public int dmDisplayFrequency;
    public int dmICMMethod; public int dmICMIntent; public int dmMediaType; public int dmDitherType; public int dmReserved1; public int dmReserved2; public int dmPanningWidth; public int dmPanningHeight;
  }
  public delegate bool EnumProc(IntPtr hMon, IntPtr hdc, ref RECT r, IntPtr data);
  [DllImport("user32.dll")] public static extern bool EnumDisplayMonitors(IntPtr hdc, IntPtr clip, EnumProc cb, IntPtr data);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern bool GetMonitorInfo(IntPtr hMon, ref MONITORINFOEX mi);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern bool EnumDisplayDevices(string dev, uint i, ref DISPLAY_DEVICE dd, uint flags);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern bool EnumDisplaySettings(string dev, int mode, ref DEVMODE dm);
  [DllImport("dxva2.dll", SetLastError=true)] public static extern bool GetNumberOfPhysicalMonitorsFromHMONITOR(IntPtr hMon, out uint n);
  [DllImport("dxva2.dll", SetLastError=true)] public static extern bool GetPhysicalMonitorsFromHMONITOR(IntPtr hMon, uint n, [Out] PHYSICAL_MONITOR[] a);
  [DllImport("dxva2.dll", SetLastError=true)] public static extern bool GetCapabilitiesStringLength(IntPtr h, out uint len);
  [DllImport("dxva2.dll", SetLastError=true, CharSet=CharSet.Ansi)] public static extern bool CapabilitiesRequestAndCapabilitiesReply(IntPtr h, StringBuilder s, uint len);
  [DllImport("dxva2.dll", SetLastError=true)] public static extern bool GetVCPFeatureAndVCPFeatureReply(IntPtr h, byte code, out uint type, out uint cur, out uint max);
  [DllImport("dxva2.dll", SetLastError=true)] public static extern bool SetVCPFeature(IntPtr h, byte code, uint val);
  [DllImport("dxva2.dll")] public static extern bool DestroyPhysicalMonitors(uint n, PHYSICAL_MONITOR[] a);
  static List<IntPtr> found;
  static bool Cb(IntPtr hMon, IntPtr hdc, ref RECT r, IntPtr d) { found.Add(hMon); return true; }
  public static List<IntPtr> Monitors() { found = new List<IntPtr>(); EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero, Cb, IntPtr.Zero); return found; }
}
'@

$UTF8 = New-Object System.Text.UTF8Encoding($false)
function Write-AgentLog([string]$Text) {
  if ($Mode -eq 'once') { [Console]::Error.WriteLine('[log] ' + $Text); return }   # stdout stays pure JSON
  try {
    if ((Test-Path $LOG_FILE) -and (Get-Item $LOG_FILE).Length -gt 200KB) { [IO.File]::Copy($LOG_FILE, $LOG_FILE + '.1', $true); [IO.File]::WriteAllText($LOG_FILE, '', $UTF8) }
    [IO.File]::AppendAllText($LOG_FILE, ((Get-Date).ToString('yyyy-MM-dd HH:mm:ss') + ' ' + $Text + "`r`n"), $UTF8)
  } catch { Write-Verbose ('log not written: ' + $_.Exception.Message) }
}
function Get-UnixTime { return [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() }
function Test-VendorCodeAllowed($Monitor) {
  # manufacturer codes mean something else (or nothing) on another brand or model: only on a mapped ASUS model
  $i = $Monitor.info
  if (-not $i -or [string]$i.maker -ne 'AUS') { return $false }
  foreach ($a in $AllowedModels) { if ($a -and ([string]$i.model).ToUpper().Contains($a.ToUpper())) { return $true } }
  return $false
}

# --- the two DDC/CI calls (kept apart so the tests can replace them) --------------------------------------------------------
function Get-VcpReply([IntPtr]$Handle, [int]$Code) {
  # returns @(current, maximum) or $null
  $ty = [uint32]0; $cur = [uint32]0; $max = [uint32]0
  if ([DdcNative]::GetVCPFeatureAndVCPFeatureReply($Handle, [byte]$Code, [ref]$ty, [ref]$cur, [ref]$max)) { return , @([int]$cur, [int]$max) }
  return $null
}
function Write-VcpValue([IntPtr]$Handle, [int]$Code, [int]$Value) {
  return [DdcNative]::SetVCPFeature($Handle, [byte]$Code, [uint32]$Value)
}

# --- capability string: list of codes and, per code, the allowed values ------------------------------------------------------
function Read-CapabilityString([IntPtr]$Handle) {
  for ($try = 1; $try -le 3; $try++) {
    $len = [uint32]0
    if ([DdcNative]::GetCapabilitiesStringLength($Handle, [ref]$len) -and $len -gt 0) {
      $sb = New-Object System.Text.StringBuilder ([int]$len)
      if ([DdcNative]::CapabilitiesRequestAndCapabilitiesReply($Handle, $sb, $len)) { return $sb.ToString() }
    }
    Start-Sleep -Milliseconds 500
  }
  return ''
}
function ConvertFrom-CapabilityString([string]$Caps) {
  # returns @{ <code int> = @(<hex tokens>) } (empty list = no list: continuous value)
  $res = @{}
  $m = [regex]::Match($Caps, 'vcp\((.*?)\)\s*(mswhql|mccs_ver|asset|mpu|$)', 'IgnoreCase')
  if (-not $m.Success) { return $res }
  $body = $m.Groups[1].Value
  $depth = 0; $tok = ''; $code = -1; $vals = New-Object System.Collections.Generic.List[string]
  foreach ($ch in $body.ToCharArray()) {
    if ($ch -eq '(') {
      if ($depth -eq 0) { if ($tok) { $code = [Convert]::ToInt32($tok, 16); $res[$code] = @(); $tok = '' }; $vals = New-Object System.Collections.Generic.List[string] }
      else { $tok = '' }
      $depth++; continue
    }
    if ($ch -eq ')') {
      if ($depth -eq 1) { if ($tok) { $vals.Add($tok); $tok = '' }; if ($code -ge 0) { $res[$code] = $vals.ToArray() } }
      $depth--; continue
    }
    if ($ch -match '[0-9A-Fa-f]') { $tok += $ch; continue }
    if ($tok) {
      if ($depth -eq 0) { $code = [Convert]::ToInt32($tok, 16); $res[$code] = @() } elseif ($depth -eq 1) { $vals.Add($tok) }
      $tok = ''
    }
  }
  if ($tok -and $depth -eq 0) { $res[[Convert]::ToInt32($tok, 16)] = @() }
  return $res
}
function Test-ValueAllowed($Monitor, [int]$Code, [int]$Value) {
  if ($Value -lt 0 -or $Value -gt 65535) { return $false }
  $read = $Monitor.codes['{0:X2}' -f $Code]
  $toks = $Monitor.cap[$Code]
  if (-not $read) {
    # write-only code: only the capability list counts
    if ($WRITE_ONLY -notcontains $Code -or -not $toks -or $toks.Count -eq 0) { return $false }
    foreach ($t in $toks) { if ([Convert]::ToInt32($t, 16) -eq $Value) { return $true } }
    return $false
  }
  if (-not $toks -or $toks.Count -eq 0) {
    # continuous: 0..max read from the monitor; a two-byte code (E9: OSD transparency / timeout) is bounded byte by byte
    $mx = [int]$read[1]
    if ($mx -gt 255) { return ((($Value -shr 8) -le ($mx -shr 8)) -and (($Value -band 0xFF) -le ($mx -band 0xFF))) }
    return ($Value -le $mx)
  }
  $exact = @(); $highs = @(); $lows = @()
  foreach ($t in $toks) {
    $x = [Convert]::ToInt32($t, 16); $exact += $x
    if ($t.Length -eq 4 -and ($x -band 0xFF) -eq 0) { $highs += ($x -shr 8) }
    if ($t.Length -le 2) { $lows += $x }
  }
  if ($exact -contains $Value) { return $true }
  if ($highs.Count -gt 0 -and $lows.Count -gt 0 -and ($highs -contains ($Value -shr 8)) -and ($lows -contains ($Value -band 0xFF))) { return $true }
  return $false
}

# --- monitors: discovery, Windows identity (EDID serial), output mode -------------------------------------------------------
$script:monitors = @{}     # serial -> monitor object
$script:knownCaps = @{}    # serial -> capability string (read once: ~4.5 s)
$script:handles = @()      # @(@{n=; a=}) to release
function Get-MonitorKey([string]$Serial, [string]$Device) {
  # Name of a monitor in state.json and in the commands. Letters and digits only: a command with anything else is refused.
  $s = $Serial -replace '[^A-Za-z0-9]', ''
  if ($s) { return $s }
  return 'NOSERIAL' + ($Device -replace '[^A-Za-z0-9]', '')
}
function Get-MonitorIdentity {
  $r = @{}
  foreach ($w in @(Get-CimInstance -Namespace root\wmi -ClassName WmiMonitorID -ErrorAction SilentlyContinue)) {
    $key = ($w.InstanceName -replace '^DISPLAY\\', '' -replace '_\d+$', '').ToUpper()
    $r[$key] = [ordered]@{
      maker = (($w.ManufacturerName | Where-Object { $_ -ne 0 } | ForEach-Object { [char]$_ }) -join '')
      model = (($w.UserFriendlyName | Where-Object { $_ -ne 0 } | ForEach-Object { [char]$_ }) -join '')
      serial = (($w.SerialNumberID | Where-Object { $_ -ne 0 } | ForEach-Object { [char]$_ }) -join '')
      manufactured = ('' + $w.YearOfManufacture + '-W' + ('{0:D2}' -f [int]$w.WeekOfManufacture))
      instance = $w.InstanceName
      connection = ''
    }
  }
  foreach ($c in @(Get-CimInstance -Namespace root\wmi -ClassName WmiMonitorConnectionParams -ErrorAction SilentlyContinue)) {
    $key = ($c.InstanceName -replace '^DISPLAY\\', '' -replace '_\d+$', '').ToUpper()
    if ($r.ContainsKey($key)) {
      $t = [int]$c.VideoOutputTechnology
      $r[$key].connection = switch ($t) { 10 { 'DisplayPort' } 11 { 'DisplayPort (embedded)' } 5 { 'HDMI' } 4 { 'DVI' } 0 { 'VGA' } default { 'type ' + $t } }
    }
  }
  return $r
}
function Clear-MonitorHandle {
  foreach ($p in $script:handles) { try { [void][DdcNative]::DestroyPhysicalMonitors($p.n, $p.a) } catch { Write-Verbose 'handle already gone' } }
  $script:handles = @()
}
function Find-Monitor {
  Clear-MonitorHandle
  $wmi = Get-MonitorIdentity
  $seen = @{}
  foreach ($hm in [DdcNative]::Monitors()) {
    $mi = New-Object DdcNative+MONITORINFOEX
    $mi.cbSize = [Runtime.InteropServices.Marshal]::SizeOf([type][DdcNative+MONITORINFOEX])
    if (-not [DdcNative]::GetMonitorInfo($hm, [ref]$mi)) { continue }
    $n = [uint32]0
    if (-not [DdcNative]::GetNumberOfPhysicalMonitorsFromHMONITOR($hm, [ref]$n) -or $n -lt 1) { continue }
    $a = New-Object 'DdcNative+PHYSICAL_MONITOR[]' ([int]$n)
    if (-not [DdcNative]::GetPhysicalMonitorsFromHMONITOR($hm, $n, $a)) { continue }
    $script:handles += @{ n = $n; a = $a }
    $dm = New-Object DdcNative+DEVMODE
    $dm.dmSize = [int16][Runtime.InteropServices.Marshal]::SizeOf([type][DdcNative+DEVMODE])
    $width = 0; $height = 0; $freq = 0
    if ([DdcNative]::EnumDisplaySettings($mi.szDevice, -1, [ref]$dm)) { $width = $dm.dmPelsWidth; $height = $dm.dmPelsHeight; $freq = $dm.dmDisplayFrequency }
    for ($i = 0; $i -lt $n; $i++) {
      $dd = New-Object DdcNative+DISPLAY_DEVICE
      $dd.cb = [Runtime.InteropServices.Marshal]::SizeOf([type][DdcNative+DISPLAY_DEVICE])
      $id = $null
      if ([DdcNative]::EnumDisplayDevices($mi.szDevice, [uint32]$i, [ref]$dd, 1)) {
        $mt = [regex]::Match($dd.DeviceID, 'DISPLAY#([^#]+)#([^#]+)#', 'IgnoreCase')
        if ($mt.Success) { $key = ($mt.Groups[1].Value + '\' + $mt.Groups[2].Value).ToUpper(); if ($wmi.ContainsKey($key)) { $id = $wmi[$key] } }
      }
      if (-not $id) { $id = [ordered]@{ maker = ''; model = $a[$i].desc; serial = ''; manufactured = ''; instance = ''; connection = '' } }
      $serial = Get-MonitorKey $id.serial $mi.szDevice
      $e = $script:monitors[$serial]
      if (-not $e) { $e = [pscustomobject]@{ serial = $serial; codes = @{}; cap = @{}; caps = ''; reachable = $false; read_at = 0; duration_ms = 0; h = [IntPtr]::Zero; plugged = $false; info = $null; lost = $false }; $script:monitors[$serial] = $e }
      $e.h = $a[$i].h
      $e.plugged = $true   # a handle of 0 is VALID (dxva2 numbers them from 0)
      $e.info = [ordered]@{ maker = $id.maker; model = $id.model; description = $a[$i].desc; manufactured = $id.manufactured; instance = $id.instance; connection = $id.connection;
                            output = $mi.szDevice; width = $width; height = $height; frequency = $freq }
      if (-not $script:knownCaps.ContainsKey($serial)) {
        $c = Read-CapabilityString $e.h
        if ($c) { $script:knownCaps[$serial] = $c; Write-AgentLog ('monitor found: ' + $serial + ' (' + $id.model + ', ' + $mi.szDevice + ')') }
      }
      if ($script:knownCaps.ContainsKey($serial)) { $e.caps = $script:knownCaps[$serial]; $e.cap = ConvertFrom-CapabilityString $e.caps }
      $seen[$serial] = $true
    }
  }
  foreach ($s in @($script:monitors.Keys)) { if (-not $seen.ContainsKey($s)) { $script:monitors[$s].reachable = $false; $script:monitors[$s].plugged = $false } }
}

# --- reading, state.json ----------------------------------------------------------------------------------------------------
function Read-VcpCode($Monitor, [int]$Code) {
  $v = Get-VcpReply $Monitor.h $Code
  if ($null -ne $v) { $Monitor.codes['{0:X2}' -f $Code] = @([int]$v[0], [int]$v[1]); return $true }
  return $false
}
function Read-Monitor($Monitor) {
  # returns $true if the monitor answered badly (less than half of the codes): the caller then pauses
  if (-not $Monitor.plugged) { $Monitor.reachable = $false; return $true }
  $list = @($Monitor.cap.Keys) + $EXTRA_CODES | Sort-Object -Unique
  if ($list.Count -eq 0) { $list = $EXTRA_CODES }
  $t0 = Get-Date; $nok = 0
  foreach ($c in $list) {
    if (Read-VcpCode $Monitor $c) { $nok++ }
    Start-Sleep -Milliseconds 20   # no burst reads: one AMD driver crash came during an HDR switch with back-to-back reads (another one with no read)
    if ($Mode -eq 'service') { Invoke-PendingCommand }
  }
  $Monitor.duration_ms = [int]((Get-Date) - $t0).TotalMilliseconds
  if ($nok -eq 0) { if (-not $Monitor.lost) { Write-AgentLog ('monitor lost: ' + $Monitor.serial) }; $Monitor.reachable = $false; $Monitor.lost = $true; return $true }
  if ($Monitor.lost) { Write-AgentLog ('monitor back: ' + $Monitor.serial) }
  $Monitor.reachable = $true; $Monitor.lost = $false; $Monitor.read_at = Get-UnixTime
  return ($nok * 2 -lt $list.Count)
}
function Get-DisplaySignature {
  # resolution, refresh rate and depth of each active output + monitor count: a change = the picture changes mode
  $s = @()
  for ($i = 0; $i -lt 16; $i++) {
    $dd = New-Object DdcNative+DISPLAY_DEVICE
    $dd.cb = [Runtime.InteropServices.Marshal]::SizeOf([type][DdcNative+DISPLAY_DEVICE])
    if (-not [DdcNative]::EnumDisplayDevices($null, [uint32]$i, [ref]$dd, 0)) { break }
    if (($dd.StateFlags -band 1) -eq 0) { continue }
    $dm = New-Object DdcNative+DEVMODE
    $dm.dmSize = [int16][Runtime.InteropServices.Marshal]::SizeOf([type][DdcNative+DEVMODE])
    if ([DdcNative]::EnumDisplaySettings($dd.DeviceName, -1, [ref]$dm)) { $s += ($dd.DeviceName + '=' + $dm.dmPelsWidth + 'x' + $dm.dmPelsHeight + '@' + $dm.dmDisplayFrequency + '/' + $dm.dmBitsPerPel) }
  }
  return (($s -join ';') + ';n=' + ([DdcNative]::Monitors()).Count)
}
function ConvertTo-StateJson {
  $l = @()
  foreach ($s in ($script:monitors.Keys | Sort-Object)) {
    $e = $script:monitors[$s]
    $codes = [ordered]@{}
    foreach ($k in ($e.codes.Keys | Sort-Object)) { $codes[$k] = $e.codes[$k] }
    $o = [ordered]@{ serial = $e.serial; reachable = $e.reachable; read_at = $e.read_at; duration_ms = $e.duration_ms }
    if ($e.info) { foreach ($k in $e.info.Keys) { $o[$k] = $e.info[$k] } }
    $o['capabilities'] = $e.caps
    $o['codes'] = $codes
    $l += [pscustomobject]$o
  }
  $root = [ordered]@{ version = $AGENT_VERSION; timestamp = (Get-UnixTime); pid = $PID; monitors = $l }
  return ($root | ConvertTo-Json -Depth 6 -Compress)
}
function Write-StateFile {
  $tmp = $STATE_FILE + '.tmp'
  [IO.File]::WriteAllText($tmp, (ConvertTo-StateJson), $UTF8)
  if (Test-Path $STATE_FILE) { [IO.File]::Replace($tmp, $STATE_FILE, [NullString]::Value) } else { [IO.File]::Move($tmp, $STATE_FILE) }
}

# --- commands from the bridge -----------------------------------------------------------------------------------------------
$script:lastCheck = Get-Date
function Get-CommandAge($File) {
  # Age with the PC clock only, so the two clocks don't have to agree. Write time, not creation time: NTFS "tunneling"
  # gives a file created under a name (long or 8.3) deleted less than 15 s ago the creation time of the deleted file,
  # so a fresh command could look stale. A command is an empty file written once, its write time is when it was queued.
  return ((Get-Date) - $File.LastWriteTime).TotalSeconds
}
function Invoke-PendingCommand {
  if (((Get-Date) - $script:lastCheck).TotalMilliseconds -lt 300) { return }
  $script:lastCheck = Get-Date
  $files = @(Get-ChildItem -LiteralPath $CMD_DIR -Filter '*.cmd' -File -ErrorAction SilentlyContinue | Sort-Object Name)
  if ($files.Count -eq 0) { return }
  # a newer command for the same monitor and code replaces the older ones (a dragged slider = a burst)
  $keep = [ordered]@{}
  foreach ($f in $files) {
    $m = [regex]::Match($f.BaseName, '^(\d{1,16})_([A-Za-z0-9]{1,40})_([0-9A-Fa-f]{2})_(?:(\d{1,5})|b([0-9A-Fa-f]{1,4})_([01])|([HL])(\d{1,3}))$')
    $age = Get-CommandAge $f
    if ($m.Success -and $age -lt $COMMAND_MAX_AGE) {
      $e0 = $script:monitors[$m.Groups[2].Value]
      if ($e0 -and -not ($e0.plugged -and $e0.reachable)) { continue }   # DDC link down (~20 s on some mode changes): the command waits
    }
    try { Remove-Item -LiteralPath $f.FullName -Force } catch { Write-AgentLog ('command could not be removed: ' + $f.Name); continue }
    if (-not $m.Success) { Write-AgentLog ('command refused (name): ' + $f.Name); continue }
    if ($age -ge $COMMAND_MAX_AGE) { Write-AgentLog (('command refused (stale: {0:N0} s, PC asleep or monitor lost): {1}' -f $age, $f.Name)); continue }
    $kind = if ($m.Groups[4].Success) { 'v' } elseif ($m.Groups[5].Success) { 'b' + $m.Groups[5].Value.ToUpper() } else { $m.Groups[7].Value }
    $keep[$m.Groups[2].Value + '_' + $m.Groups[3].Value.ToUpper() + '_' + $kind] = $m
  }
  $changed = $false
  foreach ($m in $keep.Values) {
    $serial = $m.Groups[2].Value; $code = [Convert]::ToInt32($m.Groups[3].Value, 16)
    $e = $script:monitors[$serial]
    if (-not $e -or -not $e.plugged) { Write-AgentLog ('command refused (no such monitor): ' + $m.Value); continue }
    if ($WRITABLE -notcontains $code) { Write-AgentLog ('command refused (read-only code): ' + $m.Value); continue }
    if (($code -ge 0xE0 -or $VENDOR_LOW -contains $code) -and -not (Test-VendorCodeAllowed $e)) { Write-AgentLog ('command refused (manufacturer code, monitor not in the allowed models): ' + $m.Value); continue }
    if ($m.Groups[4].Success) {
      if ($BIT_ONLY -contains $code) { Write-AgentLog ('command refused (bit by bit only): ' + $m.Value); continue }
      $v = [int]$m.Groups[4].Value
      if (-not (Test-ValueAllowed $e $code $v)) { Write-AgentLog ('command refused (value outside capabilities): ' + $m.Value); continue }
    } elseif ($m.Groups[5].Success) {
      if ($BIT_ONLY -notcontains $code) { Write-AgentLog ('command refused (this code is not set bit by bit): ' + $m.Value); continue }
      $mask = [Convert]::ToInt32($m.Groups[5].Value, 16)
      if ($mask -eq 0 -or ($mask -band ($mask - 1)) -ne 0) { Write-AgentLog ('command refused (one bit at a time): ' + $m.Value); continue }
      if ($FORBIDDEN_ON_BITS.ContainsKey($code) -and ($mask -band $FORBIDDEN_ON_BITS[$code]) -ne 0 -and $m.Groups[6].Value -eq '1') { Write-AgentLog ('command refused (forbidden bit: turning VRR back on): ' + $m.Value); continue }
      if (-not (Read-VcpCode $e $code)) { Write-AgentLog ('command refused (read before bit failed): ' + $m.Value); continue }
      $before = $e.codes['{0:X2}' -f $code]
      if ($mask -eq 0 -or ($mask -band [int]$before[1]) -ne $mask) { Write-AgentLog ('command refused (bit outside maximum): ' + $m.Value); continue }
      $v = if ($m.Groups[6].Value -eq '1') { [int]$before[0] -bor $mask } else { [int]$before[0] -band (-bnot $mask) }
    } else {
      if ($BIT_ONLY -contains $code) { Write-AgentLog ('command refused (bit by bit only): ' + $m.Value); continue }
      $byte = [int]$m.Groups[8].Value
      if ($byte -gt 255) { Write-AgentLog ('command refused (byte > 255): ' + $m.Value); continue }
      if (-not (Read-VcpCode $e $code)) { Write-AgentLog ('command refused (read before byte failed): ' + $m.Value); continue }
      $cur = [int]$e.codes['{0:X2}' -f $code][0]
      $v = if ($m.Groups[7].Value -eq 'H') { ($byte -shl 8) -bor ($cur -band 0xFF) } else { ($cur -band 0xFF00) -bor $byte }
      if (-not (Test-ValueAllowed $e $code $v)) { Write-AgentLog ('command refused (value outside capabilities): ' + $m.Value + ' -> ' + $v); continue }
    }
    $ok = Write-VcpValue $e.h $code $v
    Start-Sleep -Milliseconds 150
    $reread = if (Read-VcpCode $e $code) { [string]$e.codes['{0:X2}' -f $code][0] } else { 'unreadable' }
    Write-AgentLog (('command {0}: {1:X2}={2} written={3} read back={4}' -f $serial, $code, $v, $ok, $reread))
    # FC bit 0x80 = USB hub in standby (1 = off). Any write to FC flips it on readback. Put it back to the wanted state
    # (unchanged, or the one the command asked for) by writing the opposite bit.
    if ($code -eq 0xFC -and $m.Groups[5].Success -and $reread -ne 'unreadable') {
      $wanted = if (($mask -band 0x80) -ne 0) { $(if ($m.Groups[6].Value -eq '1') { 0x80 } else { 0 }) } else { [int]$before[0] -band 0x80 }
      if (([int]$reread -band 0x80) -ne $wanted) {
        $v2 = ([int]$reread -band (-bnot 0x80)) -bor ($wanted -bxor 0x80)
        $ok2 = Write-VcpValue $e.h $code $v2
        Start-Sleep -Milliseconds 150
        $reread2 = if (Read-VcpCode $e $code) { [string]$e.codes['{0:X2}' -f $code][0] } else { 'unreadable' }
        Write-AgentLog (('command {0}: FC USB hub standby fix {1} written={2} read back={3}' -f $serial, $v2, $ok2, $reread2))
      }
    }
    $changed = $true
  }
  if ($changed) { try { Write-StateFile } catch { Write-AgentLog ('state.json could not be written: ' + $_.Exception.Message) } }
}

# --- main -------------------------------------------------------------------------------------------------------------------
if ($MyInvocation.InvocationName -eq '.') { return }   # dot-sourced by the tests: functions only
if ($Mode -ne 'service' -and $Mode -ne 'once') { Write-Output 'usage: ddc-agent.ps1 -Mode service | -Mode once [-DataDir <folder>] -- nothing started'; exit 2 }
if ($Mode -eq 'once') {
  Find-Monitor
  foreach ($e in $script:monitors.Values) { [void](Read-Monitor $e) }
  Write-Output (ConvertTo-StateJson)
  Clear-MonitorHandle
  exit 0
}
$created = $false
$lock = New-Object System.Threading.Mutex($false, 'Local\ddc-agent', [ref]$created)
if (-not $created) { exit 0 }   # already running in this session
New-Item -ItemType Directory -Force -Path $CMD_DIR | Out-Null
Write-AgentLog ('start v' + $AGENT_VERSION + ' (pid ' + $PID + ', session ' + (Get-Process -Id $PID).SessionId + ')')
$lastEnum = [DateTime]::MinValue
$signature = ''
$quietUntil = [DateTime]::MinValue
while ($true) {
  try {
    $sig = Get-DisplaySignature
    if ($sig -ne $signature) {
      if ($signature) { Write-AgentLog ('display mode changed: pause of ' + $QUIET_PAUSE + ' s'); $quietUntil = (Get-Date).AddSeconds($QUIET_PAUSE); $lastEnum = [DateTime]::MinValue }
      $signature = $sig
    }
    if ((Get-Date) -ge $quietUntil) {
      $anyLost = @($script:monitors.Values | Where-Object { -not $_.reachable }).Count -gt 0
      if (((Get-Date) - $lastEnum).TotalSeconds -ge $ENUM_PERIOD -or $anyLost -or $script:monitors.Count -eq 0) { Find-Monitor; $lastEnum = Get-Date }
      $badAnswer = $false
      foreach ($e in @($script:monitors.Values)) { if (Read-Monitor $e) { $badAnswer = $true } }
      if ($badAnswer) { $quietUntil = (Get-Date).AddSeconds($QUIET_PAUSE) }
      Write-StateFile
    }
  } catch { Write-AgentLog ('error: ' + $_.Exception.Message) }
  $end = (Get-Date).AddSeconds($PERIOD)
  while ((Get-Date) -lt $end) {
    if ((Get-Date) -ge $quietUntil) { try { Invoke-PendingCommand } catch { Write-AgentLog ('command error: ' + $_.Exception.Message) } }
    Start-Sleep -Milliseconds 300
  }
  [void]$lock
}
