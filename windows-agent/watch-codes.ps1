# watch-codes.ps1 - prints every monitor code that changes, read from the agent's state.json every 2 s. Read only.
# This is how the codes were mapped: start it, change one OSD setting at a time, note which code moved.
# The agent must be running. The agent rereads all codes every 15 s, so wait a bit between two OSD changes.
#
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File watch-codes.ps1 [-Minutes 40] [-DataDir <folder>]
param(
  [int]$Minutes = 40,
  [string]$DataDir = (Join-Path $env:ProgramData 'ddc-agent')
)
$file = Join-Path $DataDir 'state.json'
if (-not (Test-Path $file)) { Write-Output ('state.json not found in ' + $DataDir + ' -- is the agent running?'); exit 1 }
$end = (Get-Date).AddMinutes($Minutes)
$before = @{}
$first = $true
while ((Get-Date) -lt $end) {
  try {
    $j = [System.IO.File]::ReadAllText($file) | ConvertFrom-Json
    foreach ($e in @($j.monitors)) {
      foreach ($p in $e.codes.PSObject.Properties) {
        $k = $e.serial + ' ' + $p.Name; $v = ($p.Value -join '/')
        if (-not $before.ContainsKey($k) -or $before[$k] -ne $v) {
          if (-not $first) { Write-Output ((Get-Date -Format 'HH:mm:ss') + '  ' + $k + '  ' + $before[$k] + ' -> ' + $v) }
          $before[$k] = $v
        }
      }
    }
    if ($first) { Write-Output ((Get-Date -Format 'HH:mm:ss') + '  start: ' + $before.Count + ' codes') }
    $first = $false
  } catch { Write-Verbose ('state.json being replaced, retrying: ' + $_.Exception.Message) }
  Start-Sleep -Seconds 2
}
Write-Output ((Get-Date -Format 'HH:mm:ss') + '  end')
