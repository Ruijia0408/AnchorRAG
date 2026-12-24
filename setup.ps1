<#
.SYNOPSIS
    One-click setup script for LocalRAG (Windows PowerShell).
    Creates .venv, installs core dependencies, initializes folders, generates MCP config, and runs env check.
#>
param(
    [switch]$WithMedia
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

Write-Host '=== LocalRAG One-Click Setup ===' -ForegroundColor Cyan

# 1. Locate Python
$pyCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $pyCmd) {
    Write-Host '[ERROR] 未检测到 Python，请先安装 Python 3.12+ 并勾选 Add to PATH。' -ForegroundColor Red
    exit 1
}
Write-Host "[1/5] Python: $($pyCmd.Source)"

& $pyCmd.Source -c "import sys; sys.exit(sys.version_info < (3,12))"
if ($LASTEXITCODE -ne 0) { throw '请使用 Python 3.12 或更高版本' }

# 2. Create .venv
$venvPy = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path $venvPy)) {
    Write-Host '[2/5] 正在创建虚拟环境 .venv ...'
    & $pyCmd.Source -m venv (Join-Path $Root '.venv')
    if ($LASTEXITCODE -ne 0) { throw '创建虚拟环境失败' }
} else {
    Write-Host '[2/5] 已存在 .venv，跳过创建。'
}

& $venvPy -c "import sys; sys.exit(sys.version_info < (3,12))"
if ($LASTEXITCODE -ne 0) { throw '现有虚拟环境需要 Python 3.12 或更高版本' }

# 3. Install Python dependencies
Write-Host '[3/5] 正在安装核心 Python 依赖 (requirements.txt) ...'
& $venvPy -m pip install --upgrade pip
& $venvPy -m pip install -r (Join-Path $Root 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw '核心依赖安装失败' }
if ($WithMedia) {
    Write-Host '[3b/5] 正在安装可选音视频依赖 (requirements-media.txt) ...'
    & $venvPy -m pip install -r (Join-Path $Root 'requirements-media.txt')
    if ($LASTEXITCODE -ne 0) { throw '音视频依赖安装失败' }
}

# 4. Ensure runtime directories exist
Write-Host '[4/5] 正在初始化本地目录 ...'
foreach ($d in @('Documents\00_自动归类', 'Archive', 'Background', 'Memory', 'Experience', 'Reports', 'models', 'engine')) {
    New-Item -ItemType Directory -Force -Path (Join-Path $Root $d) | Out-Null
}

# 5. Generate MCP config & check models/engine
Write-Host '[5/5] 正在生成 MCP 配置并检查本地模型/引擎 ...'
& $venvPy (Join-Path $Root 'scripts\generate_mcp_config.py')
if ($LASTEXITCODE -ne 0) { throw '生成 MCP 配置失败' }
& $venvPy (Join-Path $Root 'scripts\check_env.py')
if ($LASTEXITCODE -eq 2) {
    Write-Warning '程序已安装，检索模型尚未就绪。请双击 start_console.bat 打开管理中心，完成模型下载。'
    exit 0
}
if ($LASTEXITCODE -ne 0) { throw '环境检查失败，请按上方提示修复后重试' }

Write-Host ''
Write-Host '初始化完成！' -ForegroundColor Green
Write-Host '- 启动管理中心：双击 start_console.bat'
Write-Host '- 接入 AI 工具：在管理中心点「接入 AI 工具」一键接入 DeepSeek Harness / Antigravity / Claude Desktop / Cursor，或运行：'
Write-Host '    .venv\Scripts\python.exe scripts\generate_mcp_config.py --install dsh'
Write-Host '    (支持 dsh / antigravity / claude / cursor / codex / vscode)'
