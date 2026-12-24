"""프로필 JSON 구조를 정의하는 pydantic 모델.

필드 이름은 프롬프트의 JSON 키(한글)와 똑같이 맞춘다.
(파이썬 3는 한글 식별자를 허용한다.)
"""
from pydantic import BaseModel, ConfigDict, Field


class _Base(BaseModel):
    # 모델이 정의되지 않은 키를 더 붙여 보내도 실패시키지는 않는다.
    model_config = ConfigDict(extra="ignore")


class 말투(_Base):
    설명: str
    자주_쓰는_표현: list[str] = Field(default_factory=list)
    근거_문장: list[str] = Field(default_factory=list)


class 관심사(_Base):
    설명: str
    근거_문장: list[str] = Field(default_factory=list)


class 생각하는_방식(_Base):
    설명: str
    근거_문장: list[str] = Field(default_factory=list)
    추정: bool = False


class 기본_성향(_Base):
    말투: 말투
    관심사: 관심사
    생각하는_방식: 생각하는_방식


class 감정_패턴_항목(_Base):
    감정: str
    빈도: str
    주요_원인: list[str] = Field(default_factory=list)
    이_감정일_때_말투: str
    근거_문장: list[str] = Field(default_factory=list)


class 사건_기록_항목(_Base):
    날짜: str
    사건: str
    행동: str
    감정: str
    함께한_사람: str = ""


class Profile(_Base):
    기본_성향: 기본_성향
    감정_패턴: list[감정_패턴_항목]
    사건_기록: list[사건_기록_항목]
    반복되는_고민_바람: list[str] = Field(default_factory=list)
    이_시기에_모르는_것: list[str] = Field(default_factory=list)

    def all_evidence(self) -> list[str]:
        """프로필 안의 모든 근거 문장을 한 목록으로 모은다."""
        b = self.기본_성향
        sentences = [*b.말투.근거_문장, *b.관심사.근거_문장, *b.생각하는_방식.근거_문장]
        for item in self.감정_패턴:
            sentences.extend(item.근거_문장)
        return sentences
