# 설계: 임시 인격 설문은 계정당 한 번

## 구조
기존 구조를 그대로 쓰고 새 모듈은 만들지 않는다.

- 설문 저장: 검증 → 트랜잭션(사용자 `rev` 증가 → 설문 insert → 방 insert) → 커밋 뒤 백그라운드 생성.
- 한 번만 저장되는 보장은 이미 있는 고유 인덱스 `surveys_user_unique`가 한다. 미리 조회하거나 잠그지 않는다.
- 멈춘 방 정리는 별도 스케줄러 없이 조회와 build 때 한다.

### 잠긴 기존 테스트 변경 (사용자 승인: questions.md 3번)
새 규칙과 반대되는 7개만 tests 단계에서 고친다. AC 번호가 F-003 기준이라 이 피처의 `test_files`에는 넣지 않는다.

| 파일 | 테스트 | 바뀌는 내용 |
|---|---|---|
| backend/tests/test_f003_survey.py | test_ac_012_survey_documents_on_resubmit | 재제출은 409, 문서 그대로 |
| 〃 | test_ac_012_resubmit_failure_rolls_back | 첫 제출이 방 저장에서 실패 → 롤백 → 다시 내면 200 |
| 〃 | test_ac_013_concurrent_survey_submit | 200 하나, 409 하나 |
| 〃 | test_ac_016_every_choice_accepted | 선택지마다 새 계정 |
| 〃 | test_ac_016_resubmit_rebuilds_and_clears_chat | 재제출은 409, 재생성 없음, 대화 유지 |
| 〃 | test_ac_016_resubmit_failure_marks_failed | 생성 실패 뒤 build로 복구 |
| backend/tests/test_mock_api.py | test_ac_007_mock_response_contract[PUT /survey] | 방을 미리 만들지 않고 첫 제출로 확인 |

`backend/tests/conftest.py`는 고치지 않는다. 새 테스트는 `backend/tests/test_f005_survey_once.py`에 둔다.

## 모듈
| 파일 | 변경 |
|---|---|
| backend/app/services/survey.py | upsert → insert, 중복 키 → 409, `_RETRY_KEYS`·재실행·인격/대화 삭제 제거, 배열 답 제한 |
| backend/app/services/room.py | 만료 조건, 조회 전 만료 처리, build 조건 |
| backend/app/routers/rooms.py | `now`·`settings` 전달 |
| backend/app/routers/account.py | 설명과 409 문서화 |
| backend/app/core/templates.py | 값 안의 `{{` 벌리기 |
| backend/app/config.py, backend/.env.example | `BUILD_TIMEOUT_SECONDS` |
| docs/TimeRoom_backend_v2.md, backend/README.md | API 표, rooms 필드, 설정 설명 |

`backend/app/services/persona.py`의 `_finish`는 이미 `status=building`과 `build_id`가 같을 때만 저장하므로 바꾸지 않는다.

## 인터페이스
```python
# app/services/survey.py
MAX_ANSWER_ITEMS = 10
async def submit_survey(db, user, answers, now) -> tuple[dict, dict]   # 서명 그대로. 이미 냈으면 AppError 409

# app/services/room.py
def expired_build(settings, now) -> dict                               # 만료된 building 방의 조회 조건
async def get_room(db, user, room_id, settings, now) -> dict
async def list_rooms(db, user, settings, now) -> list[dict]
async def request_build(db, user, room_id, settings, now) -> dict
```

- `get_room`을 쓰는 `services/chat.py`는 만료 처리가 필요 없다(`building`과 `failed` 모두 이미 409). 그래서 만료 처리 없는 조회 함수를 내부에 두고 chat은 그것을 쓴다.
- `render_template`은 값에 `re.sub(r"\{(?=\{)", "{ ", 값)`을 적용한다. `{{{`도 `{ { {`가 된다. 템플릿의 남은 자리 검사는 그대로다.

## 데이터 모델
- `rooms.build_started_at`(UTC 시각) 추가. 설문 제출과 build 요청 때 쓰고, 끝나도 지우지 않는다.
- 만료 조건: `status == "building"`이고 (`build_started_at <= now - BUILD_TIMEOUT_SECONDS` 또는 필드 없음).
- 방을 처음 넣을 때 `rev=1`, `chat_gen=1`, `created_at`, `period_start`, `period_end`, `build_id`는 지금과 같다.
- 새 인덱스와 데이터 이전은 없다. 응답 모양도 그대로다.

## 에러 처리
| 상황 | 결과 |
|---|---|
| 설문 insert의 중복 키가 `user_id` 하나 | 409 `SURVEY_ALREADY_SUBMITTED` "설문은 한 번만 낼 수 있습니다." |
| 다른 중복 키, DB 오류 | 숨기지 않는다. 트랜잭션 롤백 뒤 500 |
| 배열 답 초과 | 422 `VALIDATION_ERROR` |
| 만료 처리와 새 build가 겹침 | 조건 전체를 한 번의 갱신으로 평가해 새 작업은 바뀌지 않는다 |
| 만료된 방에 build 동시 요청 | `find_one_and_update` 한 번으로 하나만 202, 나머지는 409 |

첫 제출의 응답을 못 받은 사용자는 `GET /survey`로 `room_id`를 얻는다.

알려진 제한: 정상 생성이 5분을 넘기면 `failed`로 보이고 늦은 결과는 버려진다. 실제 OpenAI를 켜기 전에 호출 시간 제한을 따로 정한다.

## 의존성
새 패키지는 없다. 테스트는 기존처럼 replica set MongoDB가 필요하다.
