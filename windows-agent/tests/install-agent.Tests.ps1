# Pester 6 tests of install-agent.ps1: what uninstall may delete, and the rights on commands\.
BeforeAll {
  . (Join-Path (Split-Path -Parent $PSScriptRoot) 'install-agent.ps1') -DataDir (Join-Path $TestDrive 'unused')
}

Describe 'Test-AgentDataDir' {
  It 'accepts a folder with the agent or its state file' {
    $d = New-Item -ItemType Directory -Path (Join-Path $TestDrive 'a1')
    New-Item -ItemType File -Path (Join-Path $d 'state.json') | Out-Null
    Test-AgentDataDir $d.FullName | Should -BeTrue
  }
  It 'refuses any other folder' {
    $d = New-Item -ItemType Directory -Path (Join-Path $TestDrive 'a2')
    New-Item -ItemType File -Path (Join-Path $d 'notes.txt') | Out-Null
    Test-AgentDataDir $d.FullName | Should -BeFalse
    Test-AgentDataDir '' | Should -BeFalse
    Test-AgentDataDir (Join-Path $TestDrive 'missing') | Should -BeFalse
  }
}

Describe 'Clear-AgentData' {
  It 'deletes the agent files and the folder when nothing else is in it' {
    $d = New-Item -ItemType Directory -Path (Join-Path $TestDrive 'b1')
    foreach ($f in 'ddc-agent.ps1', 'state.json', 'log.txt') { New-Item -ItemType File -Path (Join-Path $d $f) | Out-Null }
    New-Item -ItemType Directory -Path (Join-Path $d 'commands') | Out-Null
    New-Item -ItemType File -Path (Join-Path $d 'commands/1_X_10_5.cmd') | Out-Null
    Clear-AgentData $d.FullName | Should -BeNullOrEmpty
    Test-Path $d.FullName | Should -BeFalse
  }
  It 'keeps files that are not the agent''s' {
    $d = New-Item -ItemType Directory -Path (Join-Path $TestDrive 'b2')
    New-Item -ItemType File -Path (Join-Path $d 'ddc-agent.ps1') | Out-Null
    New-Item -ItemType File -Path (Join-Path $d 'photo.jpg') | Out-Null
    New-Item -ItemType Directory -Path (Join-Path $d 'commands') | Out-Null
    New-Item -ItemType File -Path (Join-Path $d 'commands/keep.txt') | Out-Null
    $left = Clear-AgentData $d.FullName
    $left | Should -Contain 'photo.jpg'
    Test-Path (Join-Path $d 'photo.jpg') | Should -BeTrue
    Test-Path (Join-Path $d 'commands/keep.txt') | Should -BeTrue
    Test-Path (Join-Path $d 'ddc-agent.ps1') | Should -BeFalse
  }
}

Describe 'Get-CommandDirAclArgument' {
  It 'drops inherited rights and grants only SYSTEM, Administrators and the user' {
    $a = Get-CommandDirAclArgument 'C:\ProgramData\ddc-agent\commands' 'S-1-5-21-1-2-3-1001'
    $a | Should -Contain '/inheritance:r'
    $a | Should -Contain '/grant:r'
    @($a | Where-Object { $_ -like '*:(OI)(CI)*' }) | Should -Be @('*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F', '*S-1-5-21-1-2-3-1001:(OI)(CI)M')
  }
}
