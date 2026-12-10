# japko-api — 작업 가이드

잽코 택시투어 API(FastAPI)와 서버 배포 구성. 웹은 별도 저장소 `JapkoKorea/newFront` 에 있다.
전체 구조는 `docs/ARCHITECTURE.md`.

## 실행

```bash
uv sync
uv run python main.py                         # port 5000, 자동 리로드
uv run uvicorn main:app --reload --port 5000  # 같은 것
```

웹(localhost:3000)과 같이 띄워 시험한다. CORS 기본값이 `http://localhost:3000` 이다.

## 구조

```
main.py              앱 생성, CORS, 라우터 등록, 시작할 때 테이블 생성(ensure_*_tables)
routers/             HTTP 엔드포인트. 얇게 유지 (→ routers/CLAUDE.md)
  auth/kakao.py        카카오 로그인 (인가 코드 → 액세스 토큰 + 리프레시 쿠키)
  auth/session.py      POST /api/auth/refresh, /api/auth/logout
  auth/tokens.py       토큰 발급과 쿠키 규칙
  reservations.py      예약 생성·조회·취소·변경 요청
  payments.py          계좌이체 안내·입금 신고, (비활성) 토스 카드 결제
  reviews.py           후기
  chat.py              상담 채팅 (고객, 폴링)
  admin.py             운영자 API (users.role 로 판별)
  admin_chat.py        운영자 상담 인박스
  courses.py, maps.py, seo.py
services/            비즈니스 로직과 DB 작업 (PyMySQL)
chat/                상담 채팅. service(유스케이스) → repository(SQL) / responder(봇)
  worker.py            봇 응답 워커 (python -m chat.worker, compose 의 chat-worker)
dependencies/auth.py JWT 검증, get_current_user, 운영자 판별
scripts/             DB 백업·복구(서버용), 일회성 스크립트
docs/                설계·기획·배포 문서
docker-compose.yml   서버 배포 (web + api + chat-worker + mysql)
```

## 코딩 규칙

- PEP 8, 모든 함수 시그니처에 타입 힌트
- 요청/응답은 Pydantic 모델로 정의
- 라우터는 얇게, 로직은 `services/`(상담 채팅은 `chat/service.py`)
- 환경변수는 `python-dotenv` 로 읽는다. 키·비밀값 하드코딩 금지
- 모든 라우트는 `/api` 접두어

## 금지

- `.env` 커밋
- 프로덕션 CORS 전체 허용(`*`). 쿠키 인증이라 `allow_credentials=True` 는 유지
- JWT secret, 사용자 토큰을 로그에 남기기

## 웹 저장소와 함께 고쳐야 하는 것

API 가 웹(newFront)의 값을 옮겨 적은 곳이 있다. 한쪽만 바꾸면 화면과 서버가 어긋난다.

| 무엇 | 웹(newFront) | API(이 저장소) |
|---|---|---|
| 시간당 요금 | `src/lib/pricing.js` (정본) | `chat/rule_bot.py` 의 `HOURLY_RATE_JPY` |
| 예약금 | `src/lib/pricing.js` | `.env` 의 `BASE_DEPOSIT_KRW`, `LAST_MINUTE_DEPOSIT_KRW` |
| 변경·환불 규정 | `src/products/common.js` 의 `POLICIES` | `services/change_request_service.py`, `services/refund_service.py` |
| 예약 상태 표시 | `src/lib/reservationStatus.js` | `services/reservation_admin_service.py` |
| 상품 정의 | `src/products/` | 서버는 slug 만 저장 (`services/product_catalog.py`) |
| API 응답 모양 | `src/lib/api.js` 등 호출부 | `routers/` |

## 알림 (notification_service.py)

| 시점 | 받는 사람 |
|---|---|
| 예약 접수 | 운영자 + 고객 |
| 확정 / 반려 / 취소 / 완료 | 고객 |
| 고객 취소 요청 | 운영자 |
| 결제 확인 요청 | 운영자 |

- 알림 실패가 본 작업을 막으면 안 된다. 전송 예외는 삼키고 로그만 남긴다
- `BackgroundTasks` 로 응답 뒤에 보낸다. SMTP 는 블로킹이다
- `SMTP_*` 가 없으면 조용히 건너뛴다. 카카오 이메일 동의를 안 한 고객은 주소가 없어 고객 알림만 빠진다

## 커밋

`<type>: <설명>` — `feat` `fix` `refactor` `docs` `style` `test`
