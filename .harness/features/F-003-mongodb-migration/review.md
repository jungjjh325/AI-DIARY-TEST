round: 1

# 교차 리뷰

- [minor] backend/app/routers/health.py:23 `/health`가 `PyMongoError`만 잡는다. design.md 에러 처리에는 "/health: ping·인덱스 재시도에서 나는 모든 예외 → 503"이라고 되어 있다. 지금은 `ensure_ready`/`ping`에서 `PyMongoError`가 아닌 예외가 나면 503 `{"status":"degraded","db":"error"}`가 아니라 전역 처리기의 500 `INTERNAL_ERROR`가 나간다. 실제 드라이버 오류는 거의 `PyMongoError`라서 AC-005에는 영향이 없지만, 설계 문구에 맞추려면 `except Exception`으로 넓히는 편이 낫다.
- [minor] backend/app/db.py:114 `_try_ensure_indexes`도 `PyMongoError`만 잡는다. 그래서 lifespan(main.py:41)에서 다른 종류의 예외(예: 설정·DNS 처리 중 나는 예외)가 나면 "인덱스 생성이 실패해도 앱은 뜬다"(design.md 주요 결정 4)는 보장이 깨지고 앱 시작이 실패한다. 설계 인터페이스 주석("PyMongoError면 False + 경고")과는 맞으므로 blocker는 아니다. 의도한 동작이라면 그대로 두고, 아니라면 로그에는 예외 종류만 남긴 채 `Exception`까지 넓히는 것을 고려해 볼 만하다.
- [minor] backend/app/db.py:126-137 DB에 닿지 않는 동안에는 인덱스가 준비되지 않은 상태로 들어오는 요청마다 같은 잠금 안에서 `ensure_indexes`를 차례로 다시 시도한다(시도마다 최대 `MONGODB_TIMEOUT_MS`). 그래서 장애가 나면 동시 요청의 응답 시간이 N×2초까지 길어질 수 있다. 설계("잠금 안에서 한 번 다시 시도")대로 구현한 것이지만, 다른 요청이 재시도하고 있으면 기다리지 말고 곧바로 503을 주거나, 최근 실패 시각을 기록해 짧게 쿨다운을 두는 방식을 후속 과제로 검토할 만하다.
- [minor] backend/app/main.py:12 다른 모듈의 private 함수 `_try_ensure_indexes`를 import한다. 공개 이름(예: `try_ensure_indexes`)으로 바꾸거나 `ensure_ready` 경로로 통일하는 편이 모듈 경계상 깔끔하다.
- [minor] backend/app/services/auth.py:24 이제 `to_db_time`은 어디서도 쓰지 않는 죽은 코드다(Mongo 클라이언트가 `tz_aware=True, tzinfo=UTC`이기 때문). 지우거나, `from_db_time`만 남겨도 된다.
- [minor] backend/app/services/auth.py:180-182 `signup`이 이메일 중복을 먼저 확인하기 전에 argon2 해시부터 계산한다. 이미 쓰는 이메일이면 해시 비용을 헛되이 쓰게 된다(동작에는 문제 없음, 409는 정상). 중복 사전 확인을 해시보다 앞으로 옮기는 것을 고려해 볼 만하다. 단, 가입 여부를 응답 시간으로 알아내는 공격(enumeration)을 고려해 일부러 이렇게 한 것이라면 그대로 둬도 된다.
