# Render the library MCP bundle for THIS machine, then install it.
#
#   pwsh -File tools\install-library-mcp.ps1
#   pwsh -File tools\install-library-mcp.ps1 -Python C:\path\to\python.exe -Root E:\lib
#
# It writes dsh\library-mcp\cordis.patch.yml with absolute paths for the interpreter,
# the MCP entry point and the library root, so nothing machine-specific lives in the
# repository itself. Re-run it after moving the library or changing the Python env.
param(
    [string]$Python = $env:LIBRARY_PYTHON,
    [string]$Root = $env:LIBRARY_ROOT,
    [string]$Db = $env:LIBRARY_DB,
    [string]$Source = $env:LIBRARY_SOURCE
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
if (-not $Root) { $Root = $repo }
if (-not $Db) { $Db = Join-Path $Root 'catalog\knowledge.sqlite3' }
if (-not $Source) { $Source = '' }

if (-not $Python) {
    $candidates = @(
        (Join-Path $env:USERPROFILE '.conda\envs\torch_env\python.exe'),
        (Get-Command python -ErrorAction SilentlyContinue).Source,
        (Get-Command py -ErrorAction SilentlyContinue).Source
    ) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
    if (-not $candidates) { throw 'No Python found. Pass -Python or set LIBRARY_PYTHON.' }
    $Python = $candidates
}

$mcp = Join-Path $Root 'tools\knowledge_mcp.py'
foreach ($path in @($Python, $mcp, $Db)) {
    if (-not (Test-Path $path)) { throw "Missing: $path" }
}

$bundle = Join-Path $Root 'dsh\library-mcp'
$template = Join-Path $bundle 'cordis.patch.template.yml'
$target = Join-Path $bundle 'cordis.patch.yml'
if (-not (Test-Path $template)) { throw "Missing template: $template" }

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
