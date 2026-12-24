# 프론트 화면 켜기. 2-start.bat(백엔드)을 먼저 켜 두어야 로그인·가입이 된다
. (Join-Path $PSScriptRoot "common.ps1")

if (-not (Test-Path $VenvPy)) { Fail "아직 준비가 안 됐습니다. 먼저 1-setup.bat을 실행해 주세요." }
if (Test-Port 5173) { Fail "5173번 포트를 이미 쓰고 있습니다. 열려 있는 화면 창을 닫고 다시 실행해 주세요." }
if (-not (Test-Port 8000)) { Warn "백엔드가 꺼져 있습니다. 2-start.bat도 켜 주세요." }

Ok "화면: http://localhost:5173  (끄기: Ctrl + C)"
Start-Process "http://localhost:5173"
& $VenvPy -m http.server 5173 --bind 127.0.0.1 --directory (Join-Path $RepoRoot "frontend")
