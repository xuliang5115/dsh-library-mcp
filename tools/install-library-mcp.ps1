# LEGACY (DeepSeek Harness 0.2.x): render the static mcp-client bundle for THIS machine.
#
# DeepSeek Harness 0.3+ uses the official Connectors MCP manager instead:
#   Plugins -> Connectors -> Add MCP server (stdio), or add an
#   @deepseek-ai/dsh-mcp-manager/server row to the profile's cordis.patch.yml.
# This static bundle pins @deepseek-ai/dsh-mcp-client 0.2.x and is refused by 0.3+.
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
    [string]$Source = '',
    [string]$T2wRoot = '',
    [string]$T2wExe = ''
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
Write-Warning 'DeepSeek Harness 0.3+ 请改用官方 Connectors 添加自定义 MCP；此脚本只生成 0.2.x 的静态 mcp-client bundle。'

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

# t2w（公式工具）：代码在另一个检出目录，默认找同级 t2w。
if (-not $T2wRoot) { $T2wRoot = Pick 'T2W_ROOT' '' '' }
if (-not $T2wRoot) {
    $sibling = Join-Path (Split-Path -Parent $repo) 't2w'
    if (Test-Path $sibling) { $T2wRoot = $sibling }
}
if (-not $T2wExe -and $T2wRoot) {
    $built = Join-Path $T2wRoot 'dist\cli\t2w.exe'
    if (Test-Path $built) { $T2wExe = $built }
}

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
$t2wMcp = Join-Path $PSScriptRoot 't2w_mcp.py'
$bundle = Join-Path $repo 'dsh\library-mcp'
$template = Join-Path $bundle 'cordis.patch.template.yml'
$target = Join-Path $bundle 'cordis.patch.yml'

foreach ($path in @($Python, $mcp, $t2wMcp, $template)) {
    if (-not (Test-Path $path)) { throw "Missing: $path" }
}
if (-not (Test-Path $Db)) {
    Write-Warning "Database not found yet: $Db (run tools/knowledge.py rebuild once the library has documents)"
}
if ($T2wRoot -and -not $T2wExe -and -not (Test-Path (Join-Path $T2wRoot 'src\t2w\__main__.py'))) {
    Write-Warning "T2W_ROOT=$T2wRoot 里没有 src\t2w\__main__.py，也没有 dist\cli\t2w.exe：公式工具会启动失败。"
}

# 模板与产物都按 UTF-8 读写：Get-Content 默认按 ANSI 读，中文注释会变成乱码，
# 也会把 YAML 的换行吃掉。单引号是 YAML 的不转义标量，Windows 路径里的反斜杠不会报错。
function Quote([string]$value) { return $value.Replace("'", "''") }
$text = [IO.File]::ReadAllText($template, [Text.UTF8Encoding]::new($false))
foreach ($pair in @(
    @('__PYTHON__', $Python), @('__MCP_SCRIPT__', $mcp),
    @('__ROOT__', $Root), @('__DB__', $Db), @('__SOURCE__', $Source),
    @('__T2W_MCP_SCRIPT__', $t2wMcp), @('__T2W_ROOT__', $T2wRoot),
    @('__T2W_EXE__', $T2wExe), @('__T2W_PYTHON__', $Python)
)) {
    $text = $text.Replace($pair[0], (Quote $pair[1]))
}
[IO.File]::WriteAllText($target, $text, [Text.UTF8Encoding]::new($false))

Write-Host "wrote $target"
Write-Host "  python : $Python"
Write-Host "  script : $mcp"
Write-Host "  root   : $Root"
Write-Host "  db     : $Db"
Write-Host "  source : $Source"
Write-Host "  t2w    : $t2wMcp"
Write-Host "  t2w根  : $(if ($T2wRoot) { $T2wRoot } else { '<未设置：公式工具不可用>' })"
Write-Host "  t2w exe: $(if ($T2wExe) { $T2wExe } else { '<未打包，将用 python -m t2w>' })"
Write-Host ''
Write-Host 'Legacy 0.2.x only: install (or re-install) the bundle, then reload the session:'
Write-Host "  plugin_manager action=install_bundle target=`"file:$bundle`""
Write-Host '  and verify with mcp__library__list_documents / mcp__t2w__t2w_tools'
Write-Host 'DeepSeek Harness 0.3+: add a custom MCP server in Plugins -> Connectors instead.'
