"""개발용: 카카오에 등록한 콜백 주소로 온 결과를 임시 프론트로 넘긴다. KAKAO_DEV_FRONT_URL을 줄 때만 열린다."""
import logging
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

router = APIRouter(include_in_schema=False)
PATH = "/auth/kakao/callback"


class HideCallbackQuery(logging.Filter):
    """uvicorn 접속 로그에 인가 코드가 남지 않게 콜백 주소의 쿼리를 지운다."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(PATH if isinstance(a, str) and a.startswith(PATH + "?") else a for a in record.args)
        return True


@router.get(PATH)
async def callback(request: Request) -> RedirectResponse:
    # '#' 뒤에 붙여 프론트 서버 로그에도 남지 않게 한다. state 확인은 로그인을 시작한 프론트가 한다
    params = {k: v for k, v in request.query_params.items() if k in ("code", "state", "error")}
    url = request.app.state.settings.KAKAO_DEV_FRONT_URL.rstrip("/")
    return RedirectResponse(f"{url}/#{urlencode(params)}", status_code=303,
                            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
