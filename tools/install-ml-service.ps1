# Registers the local embedding/rerank service as a logon task (Windows box).
# The service listens on 127.0.0.1:8077 and is optional: knowledge.py falls back
# to BM25 whenever it is down, so a failed start is not fatal.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $env:USERPROFILE '.conda\envs\torch_env\pythonw.exe'
$task = 'LiteratureLibrary-ML-Service'
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) { throw "Missing torch_env pythonw: $pythonw" }
$script = Join-Path $PSScriptRoot 'ml_service.py'
$arguments = '-X utf8 -B "' + $script + '"'
$existing = Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
if ($existing -and ($existing.Actions.Execute -ne $pythonw -or $existing.Actions.Arguments -ne $arguments)) {
    throw "Task $task already exists with a different action."
}
if (-not $existing) {
    $action = New-ScheduledTaskAction -Execute $pythonw -Argument $arguments -WorkingDirectory $root
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -Hidden -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 0) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    Register-ScheduledTask -TaskName $task -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description 'Local bge-m3 embedding and bge-reranker service for the literature library (127.0.0.1:8077)' | Out-Null
}
Start-ScheduledTask -TaskName $task
Start-Sleep -Seconds 2
Get-ScheduledTask -TaskName $task | Select-Object TaskName, State
try {
    $health = Invoke-RestMethod -Uri 'http://127.0.0.1:8077/health' -TimeoutSec 5 -Proxy $null
    $health | ConvertTo-Json -Compress
} catch {
    Write-Output "service not answering yet: $($_.Exception.Message)"
}
