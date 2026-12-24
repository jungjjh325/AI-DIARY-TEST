# 카카오 로그인 키 연결
. (Join-Path $PSScriptRoot "common.ps1")

if (-not (Test-Path $VenvPy) -or -not (Test-Path (Join-Path $BackendDir ".env"))) { Fail "아직 준비가 안 됐습니다. 먼저 1-setup.bat을 실행해 주세요." }
$env:PYTHONUTF8 = "1"
& $VenvPy (Join-Path $PSScriptRoot "setup_kakao.py")
Read-Host "엔터를 누르면 창을 닫습니다"
