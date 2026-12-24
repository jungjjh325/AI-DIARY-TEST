"""일기·미디어·공유 (목)."""
from datetime import date

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile

from app import mock
from app import schemas as s
from app.deps import get_current_user
from app.errors import AppError

router = APIRouter(dependencies=[Depends(get_current_user), Depends(mock.mark_mock)])


# ----- 일기 -----

@router.put("/diaries/{date}", response_model=s.DiaryOut, tags=["diaries"])
def put_diary(date: date, body: s.DiaryIn):
    """해당 날짜의 일기를 만들거나 수정한다."""
    out = mock.diary(date, body.content, body.emotion, body.emotion_reason, body.source)
    out.media = [mock.media(i) for i in body.media_ids]
    return out


@router.get("/diaries", response_model=list[s.DiaryOut], tags=["diaries"])
def list_diaries(
    from_: date | None = Query(None, alias="from"),
    to: date | None = Query(None),
):
    return [mock.diary(date(2026, 1, 15)), mock.diary(date(2026, 1, 14), emotion="평온", emotion_reason="취미·여가")]


@router.get("/diaries/{date}", response_model=s.DiaryOut, tags=["diaries"])
def get_diary(date: date):
    return mock.diary(date)


@router.delete("/diaries/{date}", status_code=204, tags=["diaries"])
def delete_diary(date: date):
    return None


# ----- 공유 -----

@router.put("/diaries/{date}/share", response_model=s.ShareOut, tags=["shares"])
def put_share(date: date, body: s.ShareIn):
    """24시간 공유를 시작한다. 이미 공유 중이면 시각을 유지한다."""
    out = mock.share(owner_nickname=mock.user().nickname, day=date)
    out.media = [mock.media(i) for i in body.media_ids]
    return out


@router.delete("/diaries/{date}/share", status_code=204, tags=["shares"])
def delete_share(date: date):
    return None


@router.get("/shares/inbox", response_model=list[s.ShareOut], tags=["shares"])
def shares_inbox():
    """상대가 나에게 공유한 일기 중 만료되지 않은 것."""
    return [mock.share()]


@router.get("/shares/mine", response_model=list[s.ShareOut], tags=["shares"])
def shares_mine():
    """내가 공유 중인 일기 중 만료되지 않은 것."""
    return [mock.share(owner_nickname=mock.user().nickname)]


# ----- 미디어 -----

@router.post("/media", response_model=s.MediaOut, status_code=201, tags=["media"])
def upload_media(file: UploadFile = File(...), kind: s.MediaKind = Form(...)):
    return mock.media(1, kind)


@router.get(
    "/media/{id}",
    tags=["media"],
    response_class=Response,
    responses={200: {"content": {"image/png": {}, "audio/webm": {}}, "description": "파일 바이트"}},
)
def get_media(id: int):
    """본인 파일 또는 활성 공유로 받은 파일."""
    return Response(content=mock.PNG_BYTES, media_type="image/png", headers={mock.MOCK_HEADER: "true"})


@router.post("/media/{id}/transcribe", response_model=s.TranscribeOut, tags=["media"])
def transcribe(id: int):
    return s.TranscribeOut(text="오늘은 아침 일찍 일어나서 산책을 했다.")


# ----- 잘못된 날짜 경로 -----
# "/diaries/2026/01/01"처럼 '/'가 들어간 날짜는 위 경로와 맞지 않아 404가 된다.
# 프론트가 원인을 알 수 있게 날짜 형식 오류(422)로 돌려준다. 반드시 맨 마지막에 둔다.

@router.api_route("/diaries/{rest:path}", methods=["GET", "PUT", "DELETE"], include_in_schema=False)
def invalid_diary_path(rest: str):
    try:
        date.fromisoformat(rest.split("/", 1)[0])
    except ValueError:
        raise AppError(422, "VALIDATION_ERROR", "입력값이 올바르지 않습니다: date (YYYY-MM-DD 형식)") from None
    # 날짜는 맞는데 하위 경로가 없는 경우
    raise AppError(404, "NOT_FOUND", "요청한 경로나 데이터를 찾을 수 없습니다.")
