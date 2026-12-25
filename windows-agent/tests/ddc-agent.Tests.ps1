# Pester 6 tests of the agent's safety checks, with a fake monitor (no DDC/CI call is made).
# They run on PowerShell 7 and on Windows PowerShell 5.1.
BeforeAll {
  $script:dataDir = Join-Path $TestDrive 'agent'
  New-Item -ItemType Directory -Force -Path (Join-Path $script:dataDir 'commands') | Out-Null
  . (Join-Path (Split-Path -Parent $PSScriptRoot) 'ddc-agent.ps1') -DataDir $script:dataDir
  $script:caps = '(prot(monitor)type(LCD)model(TEST)cmds(01 02 03 07 0C E3 F3)vcp(02 04 08 10 12 14(05 06 08 0B) 16 18 1A 52 ' +
                 '59 5A 5B 5C 5D 5E 60(0F 11 12) 62 72(50 64 78 8C A0) 87 8A 8D(01 02) AC AE B6 C0 C6 C8 C9 CA CC(02 03 04) ' +
                 'D6(01 05) DC(0100 0200 01 02 04 05 06 07 08 09 0A) DF E1 E2 E3 E4 E5 E7 E8(01 02 03) E9 EA EC(01 FF) ED F2 ' +
                 'F8 F9 FC FD FF)mswhql(1)mccs_ver(2.2))'

  function Initialize-FakeMonitor([hashtable]$Registers, [string]$Maker = 'AUS', [string]$Model = 'ROG XG27AQWMG') {
    $script:registers = $Registers
    $script:writes = New-Object System.Collections.Generic.List[object]
    $mon = [pscustomobject]@{ serial = 'TEST1'; codes = @{}; cap = (ConvertFrom-CapabilityString $script:caps); caps = $script:caps;
                              reachable = $true; read_at = 0; duration_ms = 0; h = [IntPtr]::Zero; plugged = $true; info = [ordered]@{ maker = $Maker; model = $Model }; lost = $false }
    foreach ($k in $Registers.Keys) { $mon.codes['{0:X2}' -f $k] = @($Registers[$k][0], $Registers[$k][1]) }
    $script:monitors = @{ TEST1 = $mon }
    return $mon
  }
  function Send-TestCommand([string[]]$Name, [int]$AgeSeconds = 0) {
    $dir = Join-Path $script:dataDir 'commands'
    Get-ChildItem -LiteralPath $dir -File | Remove-Item -Force
    foreach ($n in $Name) {
      $f = New-Item -ItemType File -Path (Join-Path $dir ($n + '.cmd'))
      if ($AgeSeconds) { $f.LastWriteTime = (Get-Date).AddSeconds(-$AgeSeconds) }
    }
    $script:lastCheck = [DateTime]::MinValue
    Invoke-PendingCommand
  }
  function Get-Log { $f = Join-Path $script:dataDir 'log.txt'; if (Test-Path $f) { Get-Content -Raw $f } else { '' } }
}

Describe 'ConvertFrom-CapabilityString' {
  It 'reads codes and their value lists' {
    $c = ConvertFrom-CapabilityString $script:caps
    $c[0x14] | Should -Be @('05', '06', '08', '0B')
    $c[0xDC].Count | Should -Be 11
    $c.ContainsKey(0x10) | Should -BeTrue
    $c[0x10].Count | Should -Be 0
    $c.ContainsKey(0xFF) | Should -BeTrue
  }
  It 'returns nothing for a string without vcp()' {
    (ConvertFrom-CapabilityString 'garbage').Count | Should -Be 0
  }
}

Describe 'Test-ValueAllowed' {
  BeforeAll {
    $script:mon = Initialize-FakeMonitor @{ 0x10 = @(50, 100); 0x14 = @(5, 11); 0xDC = @(0x0104, 0xFFFF); 0xE9 = @(0x5050, 0x6478) }
  }
  It 'bounds a continuous value by the maximum read' {
    Test-ValueAllowed $script:mon 0x10 100 | Should -BeTrue
    Test-ValueAllowed $script:mon 0x10 101 | Should -BeFalse
    Test-ValueAllowed $script:mon 0x10 -1 | Should -BeFalse
  }
  It 'only accepts listed values' {
    Test-ValueAllowed $script:mon 0x14 0x0B | Should -BeTrue
    Test-ValueAllowed $script:mon 0x14 0x07 | Should -BeFalse
  }
  It 'accepts a listed high byte with a listed low byte' {
    Test-ValueAllowed $script:mon 0xDC 0x0107 | Should -BeTrue
    Test-ValueAllowed $script:mon 0xDC 0x0003 | Should -BeFalse
    Test-ValueAllowed $script:mon 0xDC 0x0307 | Should -BeFalse
  }
  It 'bounds a two-byte code byte by byte' {
    Test-ValueAllowed $script:mon 0xE9 0x6478 | Should -BeTrue
    Test-ValueAllowed $script:mon 0xE9 0x6479 | Should -BeFalse
    Test-ValueAllowed $script:mon 0xE9 0x6578 | Should -BeFalse
  }
  It 'accepts a write-only code only from its list' {
    Test-ValueAllowed $script:mon 0xE8 2 | Should -BeTrue
    Test-ValueAllowed $script:mon 0xE8 9 | Should -BeFalse
  }
  It 'refuses a code that was never read and is not write-only' {
    Test-ValueAllowed $script:mon 0x12 10 | Should -BeFalse
  }
}

Describe 'Get-CommandAge' {
  It 'uses the write time, not the creation time NTFS can carry over from a deleted file' {
    $file = [pscustomobject]@{ CreationTime = (Get-Date).AddSeconds(-300); LastWriteTime = (Get-Date).AddSeconds(-5) }
    Get-CommandAge $file | Should -BeLessThan 30
  }
}

# On Windows the tests below also re-create names that a previous test just deleted (e.g. 1_TEST1_10_55 after the
# stale one), which is the NTFS tunneling case that Get-CommandAge handles.
Describe 'Invoke-PendingCommand' {
  BeforeEach {
    Mock Start-Sleep { }
    Mock Get-VcpReply { if ($script:registers.ContainsKey($Code)) { return , @($script:registers[$Code]) } return $null }
    Mock Write-VcpValue {
      $script:writes.Add(@($Code, $Value))
      $v = $Value
      if ($Code -eq 0xFC) { $v = $Value -bxor 0x80 }   # what the real monitor does on readback
      $script:registers[$Code] = @($v, $script:registers[$Code][1])
      return $true
    }
    Remove-Item -LiteralPath (Join-Path $script:dataDir 'log.txt') -ErrorAction SilentlyContinue
  }

  It 'writes an allowed value' {
    Initialize-FakeMonitor @{ 0x10 = @(50, 100) } | Out-Null
    Send-TestCommand '1_TEST1_10_55'
    $script:writes.Count | Should -Be 1
    $script:writes[0] | Should -Be @(0x10, 55)
  }
  It 'refuses a value above the maximum' {
    Initialize-FakeMonitor @{ 0x10 = @(50, 100) } | Out-Null
    Send-TestCommand '1_TEST1_10_101'
    $script:writes.Count | Should -Be 0
    Get-Log | Should -Match 'outside capabilities'
  }
  It 'refuses a code that is not in the writable list' {
    Initialize-FakeMonitor @{ 0xC0 = @(100, 65535) } | Out-Null
    Send-TestCommand '1_TEST1_C0_5'
    $script:writes.Count | Should -Be 0
    Get-Log | Should -Match 'read-only code'
  }
  It 'refuses C5, even if the monitor answers' {
    Initialize-FakeMonitor @{ 0xC5 = @(0, 4) } | Out-Null
    Send-TestCommand '1_TEST1_C5_1'
    $script:writes.Count | Should -Be 0
    Get-Log | Should -Match 'read-only code'
  }
  It 'refuses turning VRR (FD bit 0x01) on' {
    Initialize-FakeMonitor @{ 0xFD = @(0x0008, 0x7FFF) } | Out-Null
    Send-TestCommand '1_TEST1_FD_b1_1'
    $script:writes.Count | Should -Be 0
    Get-Log | Should -Match 'forbidden bit'
  }
  It 'allows turning VRR off, without touching the other bits' {
    Initialize-FakeMonitor @{ 0xFD = @(0x2009, 0x7FFF) } | Out-Null
    Send-TestCommand '1_TEST1_FD_b1_0'
    $script:writes[0] | Should -Be @(0xFD, 0x2008)
  }
  It 'refuses a whole value on a bit field' {
    Initialize-FakeMonitor @{ 0xFC = @(0x0001, 0xFFFF) } | Out-Null
    Send-TestCommand '1_TEST1_FC_5'
    $script:writes.Count | Should -Be 0
  }
  It 'refuses a bit outside the maximum' {
    Initialize-FakeMonitor @{ 0xFD = @(0x0008, 0x7FFF) } | Out-Null
    Send-TestCommand '1_TEST1_FD_b8000_1'
    $script:writes.Count | Should -Be 0
  }
  It 'puts FC bit 0x80 back after a write to FC' {
    Initialize-FakeMonitor @{ 0xFC = @(0x0081, 0xFFFF) } | Out-Null
    Send-TestCommand '1_TEST1_FC_b1_0'
    $script:writes.Count | Should -Be 2
    $script:writes[0] | Should -Be @(0xFC, 0x0080)
    $script:registers[0xFC][0] | Should -Be 0x0080
  }
  It 'sets FC bit 0x80 to what the command asked' {
    Initialize-FakeMonitor @{ 0xFC = @(0x0001, 0xFFFF) } | Out-Null
    Send-TestCommand '1_TEST1_FC_b80_1'
    $script:registers[0xFC][0] | Should -Be 0x0081
  }
  It 'writes one byte and keeps the other' {
    Initialize-FakeMonitor @{ 0xDC = @(0x0104, 0xFFFF) } | Out-Null
    Send-TestCommand '1_TEST1_DC_L7'
    $script:writes[0] | Should -Be @(0xDC, 0x0107)
  }
  It 'refuses a byte the capability string does not list' {
    Initialize-FakeMonitor @{ 0xDC = @(0x0104, 0xFFFF) } | Out-Null
    Send-TestCommand '1_TEST1_DC_L3'
    $script:writes.Count | Should -Be 0
  }
  It 'drops a malformed command' {
    Initialize-FakeMonitor @{ 0x10 = @(50, 100) } | Out-Null
    Send-TestCommand 'hello'
    $script:writes.Count | Should -Be 0
    @(Get-ChildItem (Join-Path $script:dataDir 'commands')).Count | Should -Be 0
  }
  It 'drops a stale command' {
    Initialize-FakeMonitor @{ 0x10 = @(50, 100) } | Out-Null
    Send-TestCommand '1_TEST1_10_55' -AgeSeconds 120
    $script:writes.Count | Should -Be 0
    Get-Log | Should -Match 'stale'
  }
  It 'controls a monitor without a serial number, under the name it gives it' {
    $key = Get-MonitorKey '' '\\.\DISPLAY1'
    $key | Should -BeExactly 'NOSERIALDISPLAY1'
    $mon = Initialize-FakeMonitor @{ 0x10 = @(50, 100) } 'XYZ' 'OTHER'
    $mon.serial = $key
    $script:monitors = @{ $key = $mon }
    Send-TestCommand ('1_' + $key + '_10_55')
    $script:writes.Count | Should -Be 1
  }
  It 'keeps the name of a monitor with a serial number' {
    Get-MonitorKey 'TEST0001' '\\.\DISPLAY1' | Should -BeExactly 'TEST0001'
    Get-MonitorKey 'AB-12 34_x' '\\.\DISPLAY1' | Should -BeExactly 'AB1234x'
  }
  It 'refuses a command for an unknown monitor' {
    Initialize-FakeMonitor @{ 0x10 = @(50, 100) } | Out-Null
    Send-TestCommand '1_OTHER_10_55'
    $script:writes.Count | Should -Be 0
  }
  It 'keeps only the newest command for the same code' {
    Initialize-FakeMonitor @{ 0x10 = @(50, 100) } | Out-Null
    Send-TestCommand @('1_TEST1_10_20', '2_TEST1_10_30', '3_TEST1_10_40')
    $script:writes.Count | Should -Be 1
    $script:writes[0] | Should -Be @(0x10, 40)
  }
  It 'refuses more than one bit in a command' {
    Initialize-FakeMonitor @{ 0xFD = @(0x2009, 0x7FFF) } | Out-Null
    Send-TestCommand '1_TEST1_FD_b2008_0'
    $script:writes.Count | Should -Be 0
    Get-Log | Should -Match 'one bit at a time'
  }
  It 'refuses manufacturer codes on another brand, allows standard ones' {
    Initialize-FakeMonitor @{ 0xFC = @(0x0001, 0xFFFF); 0x10 = @(50, 100) } -Maker 'DEL' -Model 'DELL U2720Q' | Out-Null
    Send-TestCommand '1_TEST1_FC_b1_0'
    $script:writes.Count | Should -Be 0
    Get-Log | Should -Match 'manufacturer code'
    Send-TestCommand '2_TEST1_10_55'
    $script:writes.Count | Should -Be 1
  }
  It 'refuses manufacturer codes on an ASUS model that is not allowed' {
    Initialize-FakeMonitor @{ 0xE5 = @(0, 4); 0xFD = @(0x0008, 0x7FFF) } -Model 'VG27AQ' | Out-Null
    Send-TestCommand @('1_TEST1_E5_2', '2_TEST1_FD_b8_0')
    $script:writes.Count | Should -Be 0
  }
  It 'allows manufacturer codes on an allowed ASUS model' {
    Initialize-FakeMonitor @{ 0xE5 = @(0, 4) } | Out-Null
    Send-TestCommand '1_TEST1_E5_2'
    $script:writes[0] | Should -Be @(0xE5, 2)
  }
  It 'refuses manufacturer codes when the maker is unknown' {
    Initialize-FakeMonitor @{ 0xE5 = @(0, 4) } -Maker '' | Out-Null
    Send-TestCommand '1_TEST1_E5_2'
    $script:writes.Count | Should -Be 0
  }
  It 'keeps a command waiting while the monitor is unreachable' {
    $m = Initialize-FakeMonitor @{ 0x10 = @(50, 100) }
    $m.reachable = $false
    Send-TestCommand '1_TEST1_10_55'
    $script:writes.Count | Should -Be 0
    @(Get-ChildItem (Join-Path $script:dataDir 'commands')).Count | Should -Be 1
  }
}

Describe 'Examples of the README' {
  BeforeAll {
    $readme = Get-Content -Raw -Encoding UTF8 (Join-Path (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) 'README.md')
    $block = [regex]::Match($readme, '(?s)```powershell\r?\n(.*?)```').Groups[1].Value
    $lines = $block -split '\r?\n'
    $script:loads = $lines[0..1]                                   # execution policy, then the agent itself (already loaded here)
    $script:example = [scriptblock]::Create(($lines | Select-Object -Skip 2) -join "`n")
  }
  BeforeEach {
    Mock Find-Monitor { }
    Mock Clear-MonitorHandle { }
    Mock Get-VcpReply { if ($script:registers.ContainsKey($Code)) { return , @($script:registers[$Code]) } return $null }
    Mock Write-VcpValue { $script:writes.Add(@($Code, $Value)); return $true }
  }
  It 'loads the agent first' {
    $script:loads | Should -Be @('Set-ExecutionPolicy -Scope Process Bypass', '. .\ddc-agent.ps1')
  }
  It 'sets the brightness, then the mode with the colour space unchanged' {
    $mon = Initialize-FakeMonitor @{ 0x10 = @(50, 100); 0xDC = @(0x0204, 0xFFFF) }
    . $script:example | Should -Be @($true, $true)
    $script:writes.Count | Should -Be 2
    $script:writes[0] | Should -Be @(0x10, 55)
    $script:writes[1] | Should -Be @(0xDC, 0x0207)
    foreach ($w in $script:writes) { Test-ValueAllowed $mon $w[0] $w[1] | Should -BeTrue }
  }
  It 'writes no mode when DC cannot be read' {
    Initialize-FakeMonitor @{ 0x10 = @(50, 100) } | Out-Null
    . $script:example | Out-Null
    $script:writes.Count | Should -Be 1
  }
}

Describe 'Write-AgentLog in -Mode once' {
  It 'keeps stdout for the JSON only' {
    $Mode = 'once'
    $out = Write-AgentLog 'monitor found' 2>$null
    $out | Should -BeNullOrEmpty
    $Mode | Should -Be 'once'
  }
}
