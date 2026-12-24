# 공통 함수: 경로, 파이썬 찾기, MongoDB 준비
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$RepoRoot   = (Resolve-Path (Join-Path $PSScriptRoot "..\..\..")).Path
$BackendDir = Join-Path $RepoRoot "backend"
$VenvDir    = Join-Path $BackendDir ".venv"
$VenvPy     = Join-Path $VenvDir "Scripts\python.exe"
$DataRoot   = Join-Path $env:LOCALAPPDATA "timeroom-dev"      # MongoDB 프로그램과 데이터는 저장소 밖에 둔다
$MongoHome  = Join-Path $DataRoot "mongodb"
$MongoData  = Join-Path $DataRoot "mongo-data"
$MongoLog   = Join-Path $DataRoot "mongod.log"
$MongoPort  = 27017

function Assert-Ready {
    if (-not (Test-Path $VenvPy) -or -not (Test-Path (Join-Path $BackendDir ".env"))) {
        Fail "아직 준비가 안 됐습니다. 먼저 1-setup.bat을 실행해 주세요."
    }
}

function Say($msg)  { Write-Host "▶ $msg" -ForegroundColor Cyan }
function Ok($msg)   { Write-Host "✔ $msg" -ForegroundColor Green }
function Warn($msg) { Write-Host "⚠ $msg" -ForegroundColor Yellow }
function Fail($msg) { Write-Host "✖ $msg" -ForegroundColor Red; Read-Host "엔터를 누르면 창을 닫습니다"; exit 1 }

# 파이썬 3.11 이상 찾기 (py 런처 → python 순서)
function Find-Python {
    foreach ($cand in @("py -3.13", "py -3.12", "py -3.11", "python")) {
        $parts = $cand.Split(" ")
        $exe = $parts[0]
        $rest = @($parts | Select-Object -Skip 1)
        if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
        try {
            $v = & $exe @rest -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
            if ($LASTEXITCODE -eq 0 -and $v) {
                $mm = "$v".Trim().Split(".")
                if ([int]$mm[0] -eq 3 -and [int]$mm[1] -ge 11) { return ,([string[]]$parts) }
            }
        } catch { }
    }
    return $null
}

function Get-Mongod {
    $exe = Get-ChildItem -Path $MongoHome -Recurse -Filter "mongod.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($exe) { return $exe.FullName } else { return $null }
}

# MongoDB 8.0 (윈도우용 압축 파일)을 공식 사이트에서 받아 저장소 밖 폴더에 푼다
function Install-MongoDB {
    if (Get-Mongod) { Ok "MongoDB가 이미 준비되어 있습니다"; return }
    Say "MongoDB 8.0 다운로드 주소를 찾는 중 (downloads.mongodb.org)"
    $feed = Invoke-RestMethod -Uri "https://downloads.mongodb.org/full.json" -UseBasicParsing
    $ver = $feed.versions |
        Where-Object { $_.version -like "8.0.*" -and $_.production_release -eq $true } |
        Select-Object -First 1
    if (-not $ver) { Fail "MongoDB 8.0 버전을 찾지 못했습니다. dev/windows/README.md의 '수동 설치'를 따라 주세요." }
    $dl = $ver.downloads |
        Where-Object { $_.target -like "windows*" -and $_.arch -eq "x86_64" -and $_.archive.url -like "*.zip" } |
        Select-Object -First 1
    if (-not $dl) { Fail "윈도우용 MongoDB 압축 파일 주소를 찾지 못했습니다. README의 '수동 설치'를 따라 주세요." }
    New-Item -ItemType Directory -Force -Path $MongoHome | Out-Null
    $zip = Join-Path $DataRoot "mongodb.zip"
    Say "MongoDB $($ver.version) 내려받는 중 (수백 MB, 몇 분 걸릴 수 있습니다)"
    $ProgressPreference = "SilentlyContinue"
    Invoke-WebRequest -Uri $dl.archive.url -OutFile $zip -UseBasicParsing
    if ($dl.archive.sha256) {
        $hash = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
        if ($hash -ne $dl.archive.sha256.ToLower()) { Remove-Item $zip; Fail "내려받은 파일의 해시가 맞지 않습니다. 다시 실행해 주세요." }
        Ok "파일 해시 확인"
    }
    Say "압축 푸는 중"
    Expand-Archive -Path $zip -DestinationPath $MongoHome -Force
    Remove-Item $zip
    if (-not (Get-Mongod)) { Fail "압축은 풀었지만 mongod.exe를 찾지 못했습니다." }
    Ok "MongoDB 준비 완료: $(Get-Mongod)"
}

# .env는 BOM 없는 UTF-8로 써야 첫 줄 키가 깨지지 않는다 (PowerShell 5.1의 -Encoding UTF8은 BOM을 붙임)
function Write-Utf8NoBom {
    param([Parameter(Mandatory)] [string]$Path, [Parameter(ValueFromPipeline)] [string]$Line)
    begin { $lines = New-Object System.Collections.Generic.List[string] }
    process { $lines.Add($Line) }
    end { [System.IO.File]::WriteAllLines($Path, $lines, (New-Object System.Text.UTF8Encoding $false)) }
}

function Test-Port($port) {
    try { $c = New-Object Net.Sockets.TcpClient; $c.Connect("127.0.0.1", $port); $c.Close(); return $true } catch { return $false }
}

# MongoDB를 replica set(rs0)으로 켜고, 처음이면 rs.initiate, 쓰기 가능할 때까지 기다린다
function Start-MongoDB {
    if (Test-Port $MongoPort) { Ok "MongoDB가 이미 켜져 있습니다 (포트 $MongoPort)"; return $null }
    $mongod = Get-Mongod
    if (-not $mongod) { Fail "MongoDB가 없습니다. 먼저 1-setup.bat을 실행해 주세요." }
    New-Item -ItemType Directory -Force -Path $MongoData | Out-Null
    Say "MongoDB 켜는 중 (이 PC에서만 접속 가능: 127.0.0.1)"
    $p = Start-Process -FilePath $mongod -WindowStyle Hidden -PassThru -ArgumentList @(
        "--replSet", "rs0", "--bind_ip", "127.0.0.1", "--port", "$MongoPort",
        "--dbpath", "`"$MongoData`"", "--logpath", "`"$MongoLog`"")
    for ($i = 0; $i -lt 30 -and -not (Test-Port $MongoPort); $i++) { Start-Sleep -Seconds 1 }
    if (-not (Test-Port $MongoPort)) { Fail "MongoDB가 켜지지 않았습니다. 로그: $MongoLog" }
    $init = @"
import time
from pymongo import MongoClient
c = MongoClient('mongodb://127.0.0.1:$MongoPort/?directConnection=true', serverSelectionTimeoutMS=5000)
try:
    c.admin.command('replSetGetStatus')
except Exception:
    c.admin.command('replSetInitiate', {'_id': 'rs0', 'members': [{'_id': 0, 'host': '127.0.0.1:$MongoPort'}]})
for _ in range(30):
    if c.admin.command('hello').get('isWritablePrimary'):
        print('ok'); break
    time.sleep(1)
else:
    raise SystemExit('primary not ready')
"@
    $out = $init | & $VenvPy -
    if ($LASTEXITCODE -ne 0) { Fail "MongoDB replica set 준비에 실패했습니다. 로그: $MongoLog" }
    Ok "MongoDB 준비됨 (replica set rs0)"
    return $p
}
