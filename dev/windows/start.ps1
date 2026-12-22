# 2단계: 서버 켜기. MongoDB(필요할 때) → 백엔드 → 브라우저로 /docs 열기
. (Join-Path $PSScriptRoot "common.ps1")

if (-not (Test-Path $VenvPy)) { Fail "아직 준비가 안 됐습니다. 먼저 1-setup.bat을 실행해 주세요." }

$mongoProc = $null
Push-Location $BackendDir
try {
    if (Test-MongoMode) {
        Write-Host "지금 코드: MongoDB 버전" -ForegroundColor White
        $mongoProc = Start-MongoDB
    } else {
        Write-Host "지금 코드: MongoDB 전환 전 버전 (SQLite 파일로 저장)" -ForegroundColor White
        $env:DATABASE_URL = "sqlite:///./timeroom_local.db"
        Say "DB 표 만들기 (alembic upgrade head)"
        & $VenvPy -m alembic upgrade head
        if ($LASTEXITCODE -ne 0) { Fail "DB 표를 만들지 못했습니다" }
    }

    if (Test-Port 8000) { Fail "8000번 포트를 이미 다른 프로그램이 쓰고 있습니다. 열려 있는 서버 창을 닫고 다시 실행해 주세요." }

    # 서버가 뜨면 브라우저를 연다 (별도 작업으로 기다렸다가 연다)
    Start-Job -ScriptBlock {
        for ($i = 0; $i -lt 60; $i++) {
            try { $c = New-Object Net.Sockets.TcpClient; $c.Connect("127.0.0.1", 8000); $c.Close(); break } catch { Start-Sleep 1 }
        }
        Start-Process "http://127.0.0.1:8000/docs"
    } | Out-Null

    Write-Host ""
    Ok "서버를 켭니다. 잠시 뒤 브라우저에 API 화면(/docs)이 열립니다."
    Write-Host "  가입:   POST /api/v1/auth/signup  → Try it out → Execute"
    Write-Host "  로그인: POST /api/v1/auth/login"
    Write-Host "  끄기:   이 창에서 Ctrl + C"
    Write-Host ""
    & $VenvPy -m uvicorn app.main:app --host 127.0.0.1 --port 8000
}
finally {
    Pop-Location
    if ($mongoProc -and -not $mongoProc.HasExited) {
        Say "MongoDB 끄는 중"
        Stop-Process -Id $mongoProc.Id -ErrorAction SilentlyContinue
    }
    Get-Job | Remove-Job -Force -ErrorAction SilentlyContinue
}
