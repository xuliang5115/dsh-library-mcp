# Registers the local embedding/rerank service as a logon task (Windows box).
# The service listens on 8077 and is optional: knowledge.py falls back to BM25
# whenever it is down, so a failed start is not fatal.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot

function Read-EnvFile([string]$path) {
    $map = @{}
    if (Test-Path -LiteralPath $path) {
        foreach ($line in Get-Content -LiteralPath $path -Encoding utf8) {
            $text = $line.Trim()
            if (-not $text -or $text.StartsWith('#') -or -not $text.Contains('=')) { continue }
            $cut = $text.IndexOf('=')
            $map[$text.Substring(0, $cut).Trim()] = $text.Substring($cut + 1).Trim().Trim('"').Trim("'")
        }
    }
    return $map
}

$file = Read-EnvFile (Join-Path $root 'library.env')

function Setting([string]$name, [string]$fallback) {
    $value = [Environment]::GetEnvironmentVariable($name)
    if (-not $value -and $file.ContainsKey($name)) { $value = $file[$name] }
    if (-not $value) { $value = $fallback }
    return $value
}

$python = Setting 'LIBRARY_PYTHON' (Join-Path $env:USERPROFILE '.conda\envs\torch_env\python.exe')
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    $found = Get-Command python -ErrorAction SilentlyContinue
    if ($found) { $python = $found.Source }
}
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "No interpreter. Set LIBRARY_PYTHON in library.env or on the environment."
}
# The service has no console: pythonw keeps it quiet, plain python still works.
$pythonw = $python -replace 'python\.exe$', 'pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) { $pythonw = $python }

$task = 'LiteratureLibrary-ML-Service'
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$script = Join-Path $PSScriptRoot 'ml_service.py'
$arguments = '-X utf8 -B "' + $script + '"'
$existing = Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
if ($existing -and ($existing.Actions.Execute -ne $pythonw -or $existing.Actions.Arguments -ne $arguments)) {
    throw "Task $task already exists with a different action. Remove it first, then rerun."
}
if (-not $existing) {
    $action = New-ScheduledTaskAction -Execute $pythonw -Argument $arguments -WorkingDirectory $root
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -Hidden -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 0) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    Register-ScheduledTask -TaskName $task -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description 'Local bge-m3 embedding and bge-reranker service for the literature library' | Out-Null
}
Start-ScheduledTask -TaskName $task
Start-Sleep -Seconds 2
Get-ScheduledTask -TaskName $task | Select-Object TaskName, State

$port = Setting 'LIBRARY_ML_PORT' '8077'
try {
    $health = Invoke-RestMethod -Uri "http://127.0.0.1:$port/health" -TimeoutSec 5 -Proxy $null
    $health | ConvertTo-Json -Compress
} catch {
    Write-Output "service not answering yet: $($_.Exception.Message)"
}
