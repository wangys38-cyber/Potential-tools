# Potential-tools 发布脚本（V12 P0-1）
# 用法：
#   .\scripts\release.ps1                      # 读 version.py，校验、测试、打包、打 tag
#   .\scripts\release.ps1 -SkipTests           # 跳过 pytest（仅限紧急，需在记录中注明）
#   .\scripts\release.ps1 -OutDir D:\builds    # 指定 zip 输出目录
#
# 产物：releases\Potential-tools-<version>.zip + SHA256，git tag v<version>
param(
    [string]$Version = '',
    [string]$OutDir = '',
    [switch]$SkipTests,
    [switch]$SkipTag,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root 'venv\Scripts\python.exe'
$Git = 'C:\Program Files\Git\cmd\git.exe'
if (-not (Test-Path $Git)) { $Git = 'git' }

function Fail([string]$msg) { Write-Host "[release] 失败：$msg" -ForegroundColor Red; exit 1 }

function Get-AppVersion([string]$dir) {
    $file = Join-Path $dir 'version.py'
    if (-not (Test-Path $file)) { Fail "未找到 $file" }
    $line = Select-String -Path $file -Pattern '^APP_VERSION\s*=\s*[''"]([^''"]+)[''"]' | Select-Object -First 1
    if (-not $line) { Fail "version.py 中未找到 APP_VERSION" }
    return $line.Matches[0].Groups[1].Value
}

function Get-ChangelogVersion([string]$dir) {
    $file = Join-Path $dir 'CHANGELOG.md'
    if (-not (Test-Path $file)) { Fail "未找到 $file" }
    $line = Select-String -Path $file -Pattern '^#\s*v?([0-9]+\.[0-9]+\.[0-9]+)' | Select-Object -First 1
    if (-not $line) { Fail "CHANGELOG.md 顶部没有 '# v<版本>' 标题" }
    return $line.Matches[0].Groups[1].Value
}

Write-Host "[release] 仓库：$Root"

# 1. 版本一致性
$appVersion = Get-AppVersion $Root
if ($Version -and $Version -ne $appVersion) {
    Fail "-Version $Version 与 version.py 的 $appVersion 不一致"
}
$Version = $appVersion
$changelogVersion = Get-ChangelogVersion $Root
if ($changelogVersion -ne $Version) {
    Fail "CHANGELOG.md 顶部版本 $changelogVersion 与 version.py 的 $Version 不一致"
}
Write-Host "[release] 版本一致：$Version"

# 2. 工作区必须干净，否则 git archive 打出的包与测试对象不一致
Push-Location $Root
& $Git update-index -q --refresh | Out-Null
$dirty = & $Git status --porcelain
if ($dirty -and -not $Force) {
    Write-Host "[release] 工作区存在未提交改动，先提交再发版（或 -Force 仅用于排查）：" -ForegroundColor Yellow
    $dirty | Select-Object -First 20 | ForEach-Object { Write-Host "  $_" }
    Pop-Location
    exit 1
}

# 3. 语法检查 + 测试
Write-Host '[release] compileall ...'
& $Python -m compileall -q -x '(^|[/\\])(venv|\.venv|node_modules|data|logs|backups|releases)([/\\]|$)' $Root | Out-Null
if ($LASTEXITCODE -ne 0) { Pop-Location; Fail "compileall 失败" }

if (-not $SkipTests) {
    Write-Host '[release] pytest tests -q ...'
    & $Python -m pytest tests -q
    if ($LASTEXITCODE -ne 0) { Pop-Location; Fail "pytest 未通过，禁止发版" }
} else {
    Write-Host '[release] 已跳过 pytest（-SkipTests）' -ForegroundColor Yellow
}

# 4. 打 tag（在打包前，保证 zip 对应 HEAD）
$tag = "v$Version"
if (-not $SkipTag) {
    $existing = & $Git tag --list $tag
    if ($existing -and -not $Force) {
        Pop-Location
        Fail "tag $tag 已存在；如需重打请先 git tag -d $tag（或 -Force）"
    }
    if ($existing) { & $Git tag -d $tag | Out-Null }
    & $Git tag -a $tag -m "Potential-tools $Version" HEAD
    if ($LASTEXITCODE -ne 0) { Pop-Location; Fail "创建 tag $tag 失败" }
    Write-Host "[release] tag：$tag -> $(& $Git rev-parse --short HEAD)"
}

# 5. 打包：只含 git 跟踪文件，天然排除 data/、logs/、venv/、releases/
$zipDir = if ($OutDir) { $OutDir } else { Join-Path $Root 'releases' }
New-Item -ItemType Directory -Force -Path $zipDir | Out-Null
$zip = Join-Path $zipDir "Potential-tools-$Version.zip"
if (Test-Path $zip) { Remove-Item -LiteralPath $zip -Force }

& $Git archive --format=zip --prefix="Potential-tools-$Version/" -o $zip HEAD
if ($LASTEXITCODE -ne 0) { Pop-Location; Fail "git archive 打包失败" }

$sha = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLower()
$size = [math]::Round((Get-Item $zip).Length / 1MB, 2)
Write-Host "[release] 包：$zip ($size MB)"
Write-Host "[release] SHA256：$sha"

Pop-Location
Write-Host "[release] 完成：$Version" -ForegroundColor Green
