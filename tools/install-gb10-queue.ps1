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

# Interpreter: LIBRARY_PYTHON, then the conda env this project started in, then PATH.
$python = Setting 'LIBRARY_PYTHON' (Join-Path $env:USERPROFILE '.conda\envs\torch_env\python.exe')
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    $found = Get-Command python -ErrorAction SilentlyContinue
    if ($found) { $python = $found.Source }
}
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "No interpreter. Set LIBRARY_PYTHON in library.env or on the environment."
}
$pythonw = [IO.Path]::ChangeExtension($python, '.exe')
if ($pythonw -match 'python\.exe$') { $pythonw = $python -replace 'python\.exe$', 'pythonw.exe' }
if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) { $pythonw = $python }

$task = 'LiteratureLibrary-GB10-Inbox'
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$script = Join-Path $PSScriptRoot 'gb10_queue.py'
$arguments = '-X utf8 -B "' + $script + '" watch'
$existing = Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
if ($existing -and ($existing.Actions.Execute -ne $pythonw -or $existing.Actions.Arguments -ne $arguments)) {
    throw "Task $task already exists with a different action. Remove it first, then rerun."
}
if (-not $existing) {
    $action = New-ScheduledTaskAction -Execute $pythonw -Argument $arguments -WorkingDirectory $root
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -Hidden -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 0) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    Register-ScheduledTask -TaskName $task -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description 'Handoff of local documents to the MinerU worker over SSH' | Out-Null
}
Start-ScheduledTask -TaskName $task
Get-ScheduledTask -TaskName $task | Select-Object TaskName, State
