# 인증번호를 진짜 메일로 보내도록 Gmail 연결
. (Join-Path $PSScriptRoot "common.ps1")

if (-not (Test-Path $VenvPy) -or -not (Test-Path (Join-Path $BackendDir ".env"))) { Fail "아직 준비가 안 됐습니다. 먼저 1-setup.bat을 실행해 주세요." }
$env:PYTHONUTF8 = "1"
& $VenvPy (Join-Path $PSScriptRoot "setup_mail.py")
Read-Host "엔터를 누르면 창을 닫습니다"
