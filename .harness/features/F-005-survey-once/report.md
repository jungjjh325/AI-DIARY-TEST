# 검증 보고서: F-005-survey-once

- 시각: 2026-12-25T06:19:26.204Z
- 결과: **✅ 통과 (done)**
- 리뷰 되돌림: 0/2

## ⚠ 승인 환경 경고
- 2026-12-25T05:48:46.722Z ⚠ design 승인이 에이전트 환경에서 실행됨(CLAUDECODE, TTY 없음). 직접 승인한 것이 맞는지 확인하세요.
- 2026-12-25T06:03:36.473Z ⚠ tests 승인이 에이전트 환경에서 실행됨(CLAUDECODE, TTY 없음). 직접 승인한 것이 맞는지 확인하세요.

## 1. 테스트 (AC + 회귀)
- 상태: pass (425/425 통과)
- 원본 로그: `.harness/features/F-005-survey-once/runs/verify-tests.log`
- 테스트 잠금: 일치

## 2. 린트 / 타입체크
- lint: 설정 안 됨(건너뜀)
- typecheck: 설정 안 됨(건너뜀)

## 3. AC↔테스트↔작업 추적

| AC | 제목 | 작업 | 테스트 |
|---|---|---|---|
| AC-001 | 두 번째 제출은 거절되고 아무것도 바뀌지 않는다 | T-001 | backend/tests/test_f005_survey_once.py:90 |
| AC-002 | 카카오로 가입한 계정도 한 번만 낼 수 있다 | T-001 | backend/tests/test_f005_survey_once.py:104 |
| AC-003 | 동시에 두 번 내면 하나만 저장된다 | T-001 | backend/tests/test_f005_survey_once.py:126 |
| AC-004 | 첫 제출이 저장 도중 실패하면 다시 낼 수 있다 | T-001 | backend/tests/test_f005_survey_once.py:142 |
| AC-005 | 인격 생성이 실패하면 저장된 답으로 다시 만든다 | T-001 | backend/tests/test_f005_survey_once.py:169 |
| AC-006 | 탈퇴하고 다시 가입하면 다시 한 번 낼 수 있다 | T-001 | backend/tests/test_f005_survey_once.py:180 |
| AC-007 | 형식이 틀린 답은 제출 횟수로 세지 않는다 | T-001 | backend/tests/test_f005_survey_once.py:190 |
| AC-008 | 너무 긴 배열 답은 저장하지 않는다 | T-001 | backend/tests/test_f005_survey_once.py:205 |
| AC-009 | 중괄호가 든 답이나 인격도 막히지 않는다 | T-002 | backend/tests/test_f005_survey_once.py:218<br>backend/tests/test_f005_survey_once.py:230<br>backend/tests/test_f005_survey_once.py:239 |
| AC-010 | 멈춘 building 방은 제한 시간 뒤 failed가 된다 | T-003 | backend/tests/test_f005_survey_once.py:248<br>backend/tests/test_f005_survey_once.py:266 |
| AC-011 | 멈춘 방은 build로 바로 복구된다 | T-003 | backend/tests/test_f005_survey_once.py:274<br>backend/tests/test_f005_survey_once.py:290 |
| AC-012 | 늦게 끝난 옛 작업은 새 결과를 덮어쓰지 못한다 | T-003 | backend/tests/test_f005_survey_once.py:302 |
| AC-013 | 제한 시간 설정은 양수만 받는다 | T-003 | backend/tests/test_f005_survey_once.py:327 |
| AC-014 | API 문서에 한 번만 낼 수 있다고 적혀 있다 | T-004 | backend/tests/test_f005_survey_once.py:339 |

- 빠진 연결 없음

## 4. 커버리지
- 설정 안 됨(건너뜀)

## 5. 교차 리뷰
- 기대 라운드: 1, review.md 라운드: 1
- blocker 0 / major 0 / minor 0

## 다음 할 일
- 사람: 최종 diff(`git diff --stat`, `git log`)를 확인한다.
