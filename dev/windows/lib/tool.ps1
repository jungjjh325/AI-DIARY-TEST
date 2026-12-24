# 파이썬 도우미(show_db.py, setup_kakao.py, setup_mail.py)를 backend 가상환경으로 실행한다
param([Parameter(Mandatory)] [string]$Script)
. (Join-Path $PSScriptRoot "common.ps1")

Assert-Ready
$env:PYTHONUTF8 = "1"
& $VenvPy (Join-Path $PSScriptRoot $Script)
exit $LASTEXITCODE
