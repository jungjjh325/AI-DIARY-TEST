# 1단계: 처음 한 번만. 파이썬 가상환경, 패키지, MongoDB, backend/.env를 준비한다
. (Join-Path $PSScriptRoot "common.ps1")

Write-Host ""
Write-Host "=== TimeRoom 백엔드 로컬 테스트 환경 준비 ===" -ForegroundColor White
Write-Host ""

$py = Find-Python
if (-not $py) {
    Warn "파이썬 3.11 이상을 찾지 못했습니다."
    Write-Host "  아래 중 하나로 설치한 뒤 이 파일을 다시 실행해 주세요."
    Write-Host "  - 명령 프롬프트에서: winget install Python.Python.3.12"
    Write-Host "  - 또는 https://www.python.org/downloads/ 에서 설치 (설치 화면에서 'Add python.exe to PATH' 체크)"
    Fail "파이썬이 필요합니다"
}
Ok "파이썬: $($py -join ' ')"

if (-not (Test-Path $VenvPy)) {
    Say "가상환경 만드는 중 (backend\.venv)"
    $exe = $py[0]; $rest = @($py | Select-Object -Skip 1)
    & $exe @rest -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) { Fail "가상환경을 만들지 못했습니다" }
}
Say "패키지 설치 중 (처음엔 몇 분 걸립니다)"
& $VenvPy -m pip install --quiet --upgrade pip
& $VenvPy -m pip install --quiet -r (Join-Path $BackendDir "requirements-dev.txt")
if ($LASTEXITCODE -ne 0) { Fail "패키지 설치에 실패했습니다" }
Ok "패키지 설치 완료"

Install-MongoDB

# backend/.env: 없을 때만 만든다 (이미 있으면 건드리지 않음)
$envFile = Join-Path $BackendDir ".env"
if (-not (Test-Path $envFile)) {
    $secret = & $VenvPy -c "import secrets; print(secrets.token_urlsafe(48))"
    @(
        "# 로컬 테스트용 (dev/windows/setup.ps1이 만듦). 커밋하지 마세요.",
        "JWT_SECRET=$secret",
        "LLM_PROVIDER=fake",
        "EMAIL_VERIFICATION_REQUIRED=true",
        "# console = 인증번호를 서버 창에 표시, smtp = 실제 메일 발송(아래 두 값 필요)",
        "EMAIL_PROVIDER=console",
        "SMTP_USER=",
        "SMTP_PASSWORD=",
        "MONGODB_URI=mongodb://127.0.0.1:$MongoPort/?replicaSet=rs0&directConnection=true",
        "MONGODB_DB=timeroom_local",
        "CORS_ORIGINS=http://localhost:5173,http://localhost:3000"
    ) | Write-Utf8NoBom -Path $envFile
    Ok "backend\.env 만듦 (JWT_SECRET은 무작위로 생성)"
} else {
    Ok "backend\.env가 이미 있어서 그대로 둡니다"
}

Write-Host ""
Ok "준비 끝! 이제 2-start.bat을 더블클릭하세요."
Read-Host "엔터를 누르면 창을 닫습니다"
