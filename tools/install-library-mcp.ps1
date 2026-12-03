# Render the library MCP bundle for THIS machine.
#
#   pwsh -File tools\install-library-mcp.ps1
#   pwsh -File tools\install-library-mcp.ps1 -Python C:\path\to\python.exe -Root E:\lib
#
# The code may live anywhere; the data directory is a separate thing. Defaults come from
# library.env next to this checkout (see library.env.example), then from the environment.
# It writes dsh\library-mcp\cordis.patch.yml with absolute paths, so nothing machine-
# specific is stored in the repository. Re-run it after moving the code or the library.
param(
    [string]$Python = '',
    [string]$Root = '',
    [string]$Db = '',
    [string]$Source = ''
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot

# library.env beside the checkout, then the environment, then built-in defaults.
$config = @{}
$envFile = Join-Path $repo 'library.env'
if (Test-Path $envFile) {
    foreach ($line in Get-Content $envFile -Encoding utf8) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith('#') -or -not $trimmed.Contains('=')) { continue }
        $name, $value = $trimmed.Split('=', 2)
        $config[$name.Trim()] = $value.Trim().Trim('"').Trim("'")
    }
}
function Pick([string]$name, [string]$value, [string]$default) {
    if ($value) { return $value }
    if ($env:LIBRARY_ROOT -and $name -eq 'LIBRARY_ROOT') { return $env:LIBRARY_ROOT }
    if ($config.ContainsKey($name) -and $config[$name]) { return $config[$name] }
    $fromEnv = [Environment]::GetEnvironmentVariable($name)
    if ($fromEnv) { return $fromEnv }
    return $default
}

if (-not $Root) { $Root = Pick 'LIBRARY_ROOT' '' (Split-Path -Parent $repo) }
if (-not $Db) { $Db = Pick 'LIBRARY_DB' '' (Join-Path $Root 'catalog\knowledge.sqlite3') }
if (-not $Source) { $Source = Pick 'LIBRARY_SOURCE' '' '' }
if (-not $Python) { $Python = Pick 'LIBRARY_PYTHON' '' '' }

if (-not $Python) {
    $candidates = @(
        (Join-Path $env:USERPROFILE '.conda\envs\torch_env\python.exe'),
        (Get-Command python -ErrorAction SilentlyContinue).Source,
        (Get-Command py -ErrorAction SilentlyContinue).Source
    ) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
    if (-not $candidates) { throw 'No Python found. Pass -Python or set LIBRARY_PYTHON.' }
    $Python = $candidates
}

$mcp = Join-Path $PSScriptRoot 'knowledge_mcp.py'
$bundle = Join-Path $repo 'dsh\library-mcp'
$template = Join-Path $bundle 'cordis.patch.template.yml'
$target = Join-Path $bundle 'cordis.patch.yml'

foreach ($path in @($Python, $mcp, $template)) {
    if (-not (Test-Path $path)) { throw "Missing: $path" }
}
if (-not (Test-Path $Db)) {
    Write-Warning "Database not found yet: $Db (run tools/knowledge.py rebuild once the library has documents)"
}

$text = Get-Content $template -Raw
$text = $text.Replace('__PYTHON__', $Python).Replace('__MCP_SCRIPT__', $mcp).
    Replace('__ROOT__', $Root).Replace('__DB__', $Db).Replace('__SOURCE__', $Source)
Set-Content -Path $target -Value $text -Encoding utf8 -NoNewline

Write-Host "wrote $target"
Write-Host "  python : $Python"
Write-Host "  script : $mcp"
Write-Host "  root   : $Root"
Write-Host "  db     : $Db"
Write-Host "  source : $Source"
Write-Host ''
Write-Host 'Next: install (or re-install) the bundle, then reload the session:'
Write-Host "  plugin_manager action=install_bundle target=`"file:$bundle`""
Write-Host '  and verify with mcp__library__list_documents'
