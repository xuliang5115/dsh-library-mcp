$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $env:USERPROFILE '.conda\envs\torch_env\pythonw.exe'
$task = 'LiteratureLibrary-GB10-Inbox'
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) { throw "Missing torch_env pythonw: $pythonw" }
$script = Join-Path $PSScriptRoot 'gb10_queue.py'
$arguments = '-X utf8 -B "' + $script + '" watch'
$existing = Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
if ($existing -and ($existing.Actions.Execute -ne $pythonw -or $existing.Actions.Arguments -ne $arguments)) {
    throw "Task $task already exists with a different action."
}
if (-not $existing) {
    $action = New-ScheduledTaskAction -Execute $pythonw -Argument $arguments -WorkingDirectory $root
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -Hidden -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 0) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    Register-ScheduledTask -TaskName $task -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description 'Handoff of local documents to GB10 MinerU over Tailscale SSH' | Out-Null
}
Start-ScheduledTask -TaskName $task
Get-ScheduledTask -TaskName $task | Select-Object TaskName,State

