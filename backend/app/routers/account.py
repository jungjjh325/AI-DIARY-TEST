"""인증·사용자·설문."""
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from pymongo.asynchronous.database import AsyncDatabase

from app import schemas as s
from app.deps import get_current_user, get_db, get_kakao, get_llm, get_mailer, get_now, get_settings_dep
from app.errors import AppError
from app.services import auth, email_verification, kakao_auth, persona, survey, users

public = APIRouter()
protected = APIRouter()


@public.post("/auth/email/send", response_model=s.EmailCodeOut, tags=["auth"])
async def send_email_code(body: s.EmailCodeIn, db: AsyncDatabase = Depends(get_db), mailer=Depends(get_mailer),
                          settings=Depends(get_settings_dep), now: datetime = Depends(get_now)):
    """가입용 인증번호를 메일로 보낸다. 5분 유효, 1분에 한 번. 너무 자주 보내면 429, 이미 가입했으면 409."""
    return await email_verification.send_code(db, body.email, mailer, settings, now)


@public.post("/auth/signup", response_model=s.TokenPair, status_code=201, tags=["auth"])
async def signup(body: s.SignupIn, db: AsyncDatabase = Depends(get_db), settings=Depends(get_settings_dep),
                 now: datetime = Depends(get_now)):
    """가입하고 바로 로그인 토큰을 받는다. 이메일 중복은 409 EMAIL_TAKEN, 인증번호가 틀리면 400 INVALID_EMAIL_CODE."""
    return await auth.signup(db, body, settings, now)


@public.post("/auth/login", response_model=s.TokenPair, tags=["auth"])
async def login(body: s.LoginIn, db: AsyncDatabase = Depends(get_db), settings=Depends(get_settings_dep),
                now: datetime = Depends(get_now)):
    """실패는 401 INVALID_CREDENTIALS."""
    return await auth.login(db, body, settings, now)


@public.get("/auth/kakao/start", response_model=s.KakaoStartOut, tags=["auth"])
async def kakao_start(settings=Depends(get_settings_dep)):
    """카카오 로그인 화면 주소. 프론트가 state를 붙여 이동하고, 돌아왔을 때 같은 값인지 확인한다."""
    return kakao_auth.start_info(settings)


@public.post("/auth/kakao", response_model=s.TokenPair | s.KakaoSignupRequired, tags=["auth"])
async def kakao_login(body: s.KakaoLoginIn, db: AsyncDatabase = Depends(get_db), client=Depends(get_kakao),
                      settings=Depends(get_settings_dep), now: datetime = Depends(get_now)):
    """카카오 인가 코드로 로그인한다. 처음 온 사람은 토큰 대신 signup_required와 signup_token을 받는다."""
    return await kakao_auth.login(db, body, client, settings, now)


@public.post("/auth/kakao/signup", response_model=s.TokenPair, status_code=201, tags=["auth"])
async def kakao_signup(body: s.KakaoSignupIn, db: AsyncDatabase = Depends(get_db),
                       settings=Depends(get_settings_dep), now: datetime = Depends(get_now)):
    """닉네임을 확인하고 가입한다. 임시표가 무효면 401, 이미 가입했으면 409."""
    return await kakao_auth.signup(db, body, settings, now)


@public.post("/auth/refresh", response_model=s.TokenPair, tags=["auth"])
async def refresh(body: s.RefreshIn, db: AsyncDatabase = Depends(get_db), settings=Depends(get_settings_dep),
                  now: datetime = Depends(get_now)):
    """refresh 토큰으로 새 토큰 쌍을 받는다. 쓴 토큰은 폐기된다. 무효하면 401 INVALID_REFRESH_TOKEN."""
    return await auth.rotate_refresh(db, body.refresh_token, settings, now)


@protected.post("/auth/logout", status_code=204, tags=["auth"])
async def logout(body: s.RefreshIn, user: dict = Depends(get_current_user),
                 db: AsyncDatabase = Depends(get_db), now: datetime = Depends(get_now)):
    """refresh 토큰을 폐기한다. 이미 무효이거나 남의 토큰이어도 204."""
    await auth.revoke_refresh(db, user, body.refresh_token, now)


@protected.delete("/users/me", status_code=204, tags=["users"])
async def delete_me(user: dict = Depends(get_current_user), db: AsyncDatabase = Depends(get_db)):
    """계정과 모든 데이터(설문·방·인격·대화·토큰)를 한 번에 삭제한다. 중간에 실패하면 아무것도 지우지 않는다."""
    await users.delete_account(db, user["_id"])


@protected.put("/survey", response_model=s.SurveyOut, tags=["survey"],
               responses={409: {"description": "이미 설문을 냈음 (SURVEY_ALREADY_SUBMITTED)"}})
async def put_survey(body: s.SurveyIn, request: Request, background: BackgroundTasks,
                     user: dict = Depends(get_current_user), db: AsyncDatabase = Depends(get_db),
                     llm=Depends(get_llm), now: datetime = Depends(get_now)):
    """설문을 저장하고 임시 인격 생성을 시작한다(방 status=building). 계정당 한 번만 낼 수 있다.

    이미 냈으면 409 SURVEY_ALREADY_SUBMITTED. 저장에 실패했으면 다시 낼 수 있고, 인격 생성만 실패했으면
    `POST /rooms/{room_id}/build`로 다시 만든다. 응답을 못 받았으면 `GET /survey`로 room_id를 확인한다.

    생성이 끝났는지는 `GET /rooms/{room_id}`의 status로 확인한다.
    """
    survey_doc, room = await survey.submit_survey(db, user, body.answers, now)
    background.add_task(persona.run_build, request.app.state.db, llm, room["_id"], room["build_id"])
    return survey.survey_out(survey_doc, room)


@protected.get("/survey", response_model=s.SurveyOut, tags=["survey"])
async def get_survey(user: dict = Depends(get_current_user), db: AsyncDatabase = Depends(get_db)):
    row = await survey.get_survey(db, user)
    room = await survey.survey_room(db, user)
    if row is None or room is None:
        raise AppError(404, "NOT_FOUND", "아직 설문을 내지 않았습니다.")
    return survey.survey_out(row, room)
