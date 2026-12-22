<#
mcst-stat-mcp v2 개발용 설치 스크립트 (Windows PowerShell)

코드는 Google Drive(G:) 같은 동기화 폴더에 두고, 가상환경·바이트코드 캐시는 이 PC의 로컬
(%LOCALAPPDATA%\mcst-stat-mcp-v2)에 만든다. 동기화 폴더에 .venv를 두면 파일 수천 개가 계속
동기화되고, 실행 중인 파일을 Drive가 잠가 오류가 날 수 있기 때문이다.

사용법 (프로젝트 폴더에서):
  powershell -ExecutionPolicy Bypass -File scripts\setup-dev.ps1
  powershell -ExecutionPolicy Bypass -File scripts\setup-dev.ps1 -DataDir "D:\내자료\mcst-data"
  powershell -ExecutionPolicy Bypass -File scripts\setup-dev.ps1 -Test     # 설치 후 오프라인 테스트까지

다른 PC에서도 같은 명령을 한 번 실행하면 그 PC용 가상환경이 만들어진다.
이 스크립트는 Claude 설정 파일을 직접 고치지 않는다. 마지막에 붙여넣을 설정을 보여 줄 뿐이다.
#>
param(
    [string]$DataDir = "",
    [switch]$Test
)
$ErrorActionPreference = "Stop"

$ProjectDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$LocalBase  = Join-Path $env:LOCALAPPDATA "mcst-stat-mcp-v2"
$VenvDir    = Join-Path $LocalBase ".venv"
$PycacheDir = Join-Path $LocalBase "pycache"
if (-not $DataDir) { $DataDir = Join-Path (Split-Path $ProjectDir -Parent) "mcst-data" }

$uvCmd = Get-Command uv -ErrorAction SilentlyContinue
if (-not $uvCmd) {
    Write-Host "uv가 설치되어 있지 않습니다. 먼저 설치하세요:  winget install --id astral-sh.uv -e" -ForegroundColor Yellow
    exit 1
}
$uv = $uvCmd.Source

New-Item -ItemType Directory -Force -Path $LocalBase | Out-Null
New-Item -ItemType Directory -Force -Path $DataDir   | Out-Null

# 이 프로세스에서만 쓰는 환경변수 (시스템 설정은 건드리지 않음)
$env:UV_PROJECT_ENVIRONMENT = $VenvDir
$env:PYTHONPYCACHEPREFIX    = $PycacheDir
$env:PYTHONUTF8             = "1"

Write-Host "프로젝트 폴더 : $ProjectDir"
Write-Host "가상환경(로컬): $VenvDir"
Write-Host "원천데이터 폴더: $DataDir"
Write-Host ""

Push-Location $ProjectDir
try {
    & $uv sync
    if ($LASTEXITCODE -ne 0) { throw "uv sync 실패 (코드 $LASTEXITCODE)" }
    if ($Test) {
        & $uv run --no-sync pytest -q
        if ($LASTEXITCODE -ne 0) { throw "테스트 실패 (코드 $LASTEXITCODE)" }
    }
} finally {
    Pop-Location
}

$server = [ordered]@{
    command = $uv
    args    = @("run", "--no-sync", "--quiet", "--directory", $ProjectDir, "mcst-stat-mcp")
    env     = [ordered]@{
        UV_PROJECT_ENVIRONMENT = $VenvDir
        PYTHONPYCACHEPREFIX    = $PycacheDir
        PYTHONUTF8             = "1"
        MCST_DATA_DIR          = $DataDir
        MCST_API_KEY           = "PASTE_KEY_OR_ISSUED_URL"
    }
}
$snippet = [ordered]@{ mcpServers = [ordered]@{ "mcst-stat-v2" = $server } } | ConvertTo-Json -Depth 6

Write-Host ""
Write-Host "설치 완료." -ForegroundColor Green
Write-Host "Claude Desktop 설정 파일(claude_desktop_config.json)의 mcpServers 안에 아래 'mcst-stat-v2' 항목을 더하세요."
Write-Host "MCST_API_KEY에는 문화셈터에서 발급받은 키나, 발급 화면의 URL을 통째로 넣어도 됩니다."
Write-Host "(한글 경로는 \uXXXX 형태로 보이지만 JSON에서 그대로 유효합니다.)"
Write-Host ""
Write-Host $snippet
