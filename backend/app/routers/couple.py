"""커플 연결 (목)."""
from datetime import timedelta

from fastapi import APIRouter, Depends

from app import mock
from app import schemas as s
from app.deps import get_current_user

router = APIRouter(tags=["couple"], dependencies=[Depends(get_current_user), Depends(mock.mark_mock)])


@router.post("/couple/invites", response_model=s.InviteOut, status_code=201)
def create_invite():
    return s.InviteOut(code="ABCD1234", expires_at=mock.NOW + timedelta(hours=24))


@router.post("/couple/accept", response_model=s.CoupleOut)
def accept_invite(body: s.AcceptIn):
    """초대 코드로 연결한다. 자기 초대·중복 연결은 거부한다."""
    return mock.couple()


@router.get("/couple", response_model=s.CoupleOut)
def get_couple():
    return mock.couple()


@router.delete("/couple", status_code=204)
def end_couple():
    """커플을 해제한다. 공유본은 즉시 삭제되고 원본 일기는 남는다."""
    return None
