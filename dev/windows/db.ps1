# 가입한 회원이 DB에 들어갔는지 보기. 2-start.bat이 켜져 있어야 한다
. (Join-Path $PSScriptRoot "common.ps1")

if (-not (Test-Path $VenvPy)) { Fail "아직 준비가 안 됐습니다. 먼저 1-setup.bat을 실행해 주세요." }
$env:PYTHONUTF8 = "1"
& $VenvPy (Join-Path $PSScriptRoot "show_db.py")
