# 카카오 로그인 체험 (PR #2 코드, 확인용). 카카오 키가 필요하다
. (Join-Path $PSScriptRoot "common.ps1")

$KakaoDir = Join-Path (Split-Path $RepoRoot -Parent) "AI-DIARY-kakao"
$Redirect = "http://localhost:8000/auth/kakao/callback"

Write-Host ""
Write-Host "=== 카카오 로그인 체험 (PR #2 코드, 확인용) ===" -ForegroundColor White
Write-Host "먼저 Kakao Developers에서 아래를 해 두어야 합니다 (dev/windows/README.md 참고):"
Write-Host "  - 카카오 로그인 사용 설정 ON"
Write-Host "  - Redirect URI에 정확히 $Redirect 등록"
Write-Host "  - 플랫폼 Web에 http://localhost:8000 등록, 동의항목에 닉네임"
Write-Host ""

if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Fail "git이 필요합니다 (winget install Git.Git)" }
$py = Find-Python
if (-not $py) { Fail "파이썬 3.11 이상이 필요합니다. 먼저 1-setup.bat을 실행해 보세요." }

if (-not (Test-Path $KakaoDir)) {
    Say "PR #2 코드를 옆 폴더에 받는 중: $KakaoDir"
    git -C $RepoRoot fetch origin feature/kakao-login-backend
    if ($LASTEXITCODE -ne 0) { Fail "PR #2 브랜치를 받지 못했습니다" }
    git -C $RepoRoot worktree add --detach $KakaoDir FETCH_HEAD
    if ($LASTEXITCODE -ne 0) { Fail "옆 폴더에 코드를 꺼내지 못했습니다" }
}

$kVenvPy = Join-Path $KakaoDir ".venv\Scripts\python.exe"
if (-not (Test-Path $kVenvPy)) {
    Say "가상환경 만드는 중"
    $exe = $py[0]; $rest = @($py | Select-Object -Skip 1)
    & $exe @rest -m venv (Join-Path $KakaoDir ".venv")
}
Say "패키지 설치 중"
& $kVenvPy -m pip install --quiet -r (Join-Path $KakaoDir "backend\requirements.txt")
if ($LASTEXITCODE -ne 0) { Fail "패키지 설치에 실패했습니다" }

$envFile = Join-Path $KakaoDir ".env"
if (-not (Test-Path $envFile)) {
    Write-Host ""
    Write-Host "카카오 키를 입력하세요. 이 PC의 $envFile 에만 저장되고 어디에도 올라가지 않습니다." -ForegroundColor White
    $restKey = Read-Host "REST API 키"
    $sec  = Read-Host "Client Secret 코드" -AsSecureString
    $secPlain = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
    $sess = & $kVenvPy -c "import secrets; print(secrets.token_urlsafe(32))"
    @(
        "KAKAO_REST_API_KEY=$($restKey.Trim())",
        "KAKAO_CLIENT_SECRET=$($secPlain.Trim())",
        "KAKAO_REDIRECT_URI=$Redirect",
        "SESSION_SECRET=$sess",
        "FRONTEND_URL=http://localhost:8000/auth/me"
    ) | Write-Utf8NoBom -Path $envFile
    Ok "키 저장 완료 (키를 바꾸려면 $envFile 을 지우고 다시 실행)"
}

if (Test-Port 8000) { Fail "8000번 포트를 이미 쓰고 있습니다. 2-start.bat 창이 열려 있으면 닫고 다시 실행해 주세요." }

Start-Job -ScriptBlock {
    for ($i = 0; $i -lt 60; $i++) {
        try { $c = New-Object Net.Sockets.TcpClient; $c.Connect("127.0.0.1", 8000); $c.Close(); break } catch { Start-Sleep 1 }
    }
    Start-Process "http://localhost:8000/auth/kakao/login"
} | Out-Null

Write-Host ""
Ok "서버를 켭니다. 잠시 뒤 브라우저에 카카오 로그인 화면이 열립니다."
Write-Host "  성공하면 내 닉네임이 담긴 화면({`"id`": ..., `"nickname`": ...})이 보입니다."
Write-Host "  실패하면 주소창의 login_error= 값을 README에서 찾아보세요."
Write-Host "  끄기: 이 창에서 Ctrl + C"
Write-Host ""
Push-Location $KakaoDir
try { & $kVenvPy -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 }
finally { Pop-Location; Get-Job | Remove-Job -Force -ErrorAction SilentlyContinue }
