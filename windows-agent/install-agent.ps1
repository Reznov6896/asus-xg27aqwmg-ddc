# install-agent.ps1 - installs (or removes) ddc-agent.ps1 as a scheduled task that starts at logon of the current user.
# Run it from an ELEVATED PowerShell, as the user who will be logged in at the monitor, with ddc-agent.ps1 next to it.
#
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File install-agent.ps1 -Action install | status | restart | uninstall
#   install   : creates the data folder, copies the agent, restricts commands\ to SYSTEM, Administrators and the current
#               user, registers the task (at logon, interactive, not elevated, no window, restarted 3 times if it
#               stops), then starts it. -AllowedModels "XG27AQWMG,OTHER" passes the models whose ASUS codes may be written.
#   restart   : stops the agent and starts the task again (install does it too, after a new agent version).
#   uninstall : stops the agent, removes the task, then deletes only the agent's own files (refused if -DataDir
#               holds neither ddc-agent.ps1 nor state.json).
#   status    : task, process, age of state.json, end of the log.
param(
  [string]$Action = '',
  [string]$DataDir = (Join-Path $env:ProgramData 'ddc-agent'),
  [string]$TaskName = 'DDC-Agent',
  [string]$AllowedModels = 'XG27AQWMG'
)
$AGENT_FILES = @('ddc-agent.ps1', 'state.json', 'state.json.tmp', 'log.txt', 'log.txt.1')

function Get-AgentProcess {
  return @(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -like '*ddc-agent.ps1*-Mode service*' })
}
function Test-AgentDataDir([string]$Path) {
  # an agent folder has the agent or its state file in it; anything else is not ours to delete
  if (-not $Path -or -not (Test-Path -LiteralPath $Path -PathType Container)) { return $false }
  return ((Test-Path -LiteralPath (Join-Path $Path 'ddc-agent.ps1')) -or (Test-Path -LiteralPath (Join-Path $Path 'state.json')))
}
function Clear-AgentData([string]$Path) {
  # deletes the agent's files and commands\*.cmd, then the folders only if they are empty; returns what is left
  foreach ($f in $AGENT_FILES) { $p = Join-Path $Path $f; if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Force } }
  $cmd = Join-Path $Path 'commands'
  if (Test-Path -LiteralPath $cmd) {
    Get-ChildItem -LiteralPath $cmd -Filter '*.cmd' -File | Remove-Item -Force
    if (-not (Get-ChildItem -LiteralPath $cmd -Force)) { Remove-Item -LiteralPath $cmd -Force }
  }
  if (-not (Get-ChildItem -LiteralPath $Path -Force)) { Remove-Item -LiteralPath $Path -Force; return @() }
  return @(Get-ChildItem -LiteralPath $Path -Force | ForEach-Object { $_.Name })
}
function Get-CommandDirAclArgument([string]$Path, [string]$UserSid) {
  # commands\ = what the agent will write to the monitor: only SYSTEM, Administrators and the agent's user
  return @($Path, '/inheritance:r', '/grant:r', '*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F', ('*' + $UserSid + ':(OI)(CI)M'), '/Q')
}
function Get-AgentStatus {
  $t = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
  if (-not $t) { 'task: missing' } else {
    $i = Get-ScheduledTaskInfo -TaskName $TaskName
    'task: ' + $t.State + '; user ' + $t.Principal.UserId + '; level ' + $t.Principal.RunLevel + '; logon ' + $t.Principal.LogonType + '; last run ' + $i.LastRunTime + '; result ' + $i.LastTaskResult
  }
  $p = Get-AgentProcess
  'agent: ' + $p.Count + ' process(es)' + $(if ($p.Count) { ' (pid ' + (($p | ForEach-Object { $_.ProcessId }) -join ',') + ', session ' + ((Get-Process -Id $p[0].ProcessId -ErrorAction SilentlyContinue).SessionId) + ')' } else { '' })
  $f = Join-Path $DataDir 'state.json'
  if (Test-Path $f) { 'state.json: ' + [int]((Get-Date) - (Get-Item $f).LastWriteTime).TotalSeconds + ' s old' } else { 'state.json: missing' }
  if (Test-Path "$DataDir\ddc-agent.ps1") { 'agent sha256: ' + (Get-FileHash -Algorithm SHA256 "$DataDir\ddc-agent.ps1").Hash.Substring(0, 8) }
  if (Test-Path "$DataDir\log.txt") { Get-Content "$DataDir\log.txt" -Tail 6 }
}

if ($MyInvocation.InvocationName -eq '.') { return }   # dot-sourced by the tests: functions only
switch ($Action) {
  'status' { Get-AgentStatus; exit 0 }
  'uninstall' {
    if ((Test-Path -LiteralPath $DataDir) -and -not (Test-AgentDataDir $DataDir)) { 'REFUSED: ' + $DataDir + ' has neither ddc-agent.ps1 nor state.json -- nothing done'; exit 1 }
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    $p = Get-AgentProcess
    foreach ($x in $p) { Stop-Process -Id $x.ProcessId -Force -ErrorAction SilentlyContinue }
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    $left = @()
    if (Test-Path -LiteralPath $DataDir) { $left = Clear-AgentData $DataDir }
    'uninstalled: ' + $p.Count + ' agent(s) stopped; task gone = ' + (-not (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue)) + '; folder gone = ' + (-not (Test-Path $DataDir)) + $(if ($left.Count) { '; kept (not ours): ' + ($left -join ', ') } else { '' })
    exit 0
  }
  'restart' {
    $p = Get-AgentProcess
    foreach ($x in $p) { Stop-Process -Id $x.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 1
    Start-ScheduledTask -TaskName $TaskName
    Start-Sleep -Seconds 4
    'restart: ' + $p.Count + ' agent(s) stopped, task started'
    Get-AgentStatus
    exit 0
  }
  'install' { }
  default { 'usage: -Action install | status | restart | uninstall -- nothing done'; exit 2 }
}
$ErrorActionPreference = 'Stop'
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { 'FAILED: not elevated -- nothing installed'; exit 1 }
$src = Join-Path $PSScriptRoot 'ddc-agent.ps1'
if (-not (Test-Path $src)) { 'FAILED: ddc-agent.ps1 not found next to the installer -- nothing installed'; exit 1 }
if ($AllowedModels -notmatch '^[A-Za-z0-9,]*$') { 'FAILED: -AllowedModels takes model names separated by commas -- nothing installed'; exit 1 }
New-Item -ItemType Directory -Force -Path "$DataDir\commands" | Out-Null
# the agent runs NOT elevated: it must be able to write its state and delete commands dropped by an elevated SSH session
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
& icacls.exe $DataDir /grant ('*' + $sid + ':(OI)(CI)M') /T /Q | Out-Null
if ($LASTEXITCODE -ne 0) { 'FAILED: folder rights (icacls exit code ' + $LASTEXITCODE + ')'; exit 1 }
& icacls.exe (Get-CommandDirAclArgument "$DataDir\commands" $sid) | Out-Null
if ($LASTEXITCODE -ne 0) { 'FAILED: commands folder rights (icacls exit code ' + $LASTEXITCODE + ')'; exit 1 }
$p = Get-AgentProcess
foreach ($x in $p) { Stop-Process -Id $x.ProcessId -Force -ErrorAction SilentlyContinue }
Copy-Item -LiteralPath $src -Destination "$DataDir\ddc-agent.ps1" -Force
$user = $env:COMPUTERNAME + '\' + $env:USERNAME
$taskArgs = '--headless powershell.exe -NoProfile -ExecutionPolicy Bypass -File "' + $DataDir + '\ddc-agent.ps1" -Mode service -DataDir "' + $DataDir + '" -AllowedModels "' + $AllowedModels + '"'
$taskAction = New-ScheduledTaskAction -Execute 'conhost.exe' -Argument $taskArgs
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable
Register-ScheduledTask -TaskName $TaskName -Action $taskAction -Trigger $trigger -Principal $principal -Settings $settings -Description 'DDC/CI agent for Home Assistant. Remove with: install-agent.ps1 -Action uninstall' -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName
Start-Sleep -Seconds 6
'installed: ' + $p.Count + ' old agent(s) stopped; agent sha256 ' + (Get-FileHash -Algorithm SHA256 "$DataDir\ddc-agent.ps1").Hash.Substring(0, 8)
Get-AgentStatus
