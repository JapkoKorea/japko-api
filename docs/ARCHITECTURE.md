# 서비스 아키텍처

잽코 택시투어(`japkokorea.com`)는 홋카이도 비에이·후라노 전세 택시투어를 예약하는 사이트다.
손님은 사이트에서 예약하고 예약금만 낸다. 택시 요금은 투어 당일 현지에서 기사님께 낸다.

## 1. 한눈에 보기

```mermaid
flowchart LR
    U[브라우저] -->|japkokorea.com| W[web<br/>Next.js 15]
    U -->|api.japkokorea.com<br/>예약, 로그인, 결제, 상담| A[api<br/>FastAPI]
    W -.->|코스 상세 조회<br/>실패 시 정적 데이터| A
    U -.->|지도 표시, 장소 검색, 경로| G[Google Maps JS<br/>Places, Routes]
    U -.->|로그인 동의 화면| K[카카오 OAuth]
    A --> M[(MySQL 8<br/>japko_local)]
    CW[chat-worker<br/>상담 봇 응답] --> M
    A -->|토큰 교환, 사용자 정보| K
    A -->|주문 대조| N[네이버 커머스 API]
    A -->|알림 메일| S[SMTP]
    B[상담 백엔드<br/>JapkoKorea/Backend] --> M
```

- **아직 운영 서버는 없다.** 위 그림은 배포 목표 구성이다. 바깥에서 HTTPS 를 받는 앞단(TLS)도 아직 정하지 않았다(6장)
- web 은 화면(HTML·JS)만 내려준다. 예약, 로그인, 결제, 상담 같은 API 호출은 그 화면이 브라우저에서 api 로 직접 보낸다
- web 서버가 api 를 직접 부르는 곳은 코스 상세 화면(`/tours/[id]`)의 코스 조회 하나다. 실패하면 web 안의 정적 코스 데이터로 보여준다. 지금은 공개 주소(`NEXT_PUBLIC_API_BASE_URL`)로 부르므로, 서버에 올리면 서버 안 주소(`http://api:8000`)로 바꾸는 편이 낫다
- 지금 로컬 개발은 브라우저가 `localhost:3000`(웹)과 `localhost:5000`(API)에 직접 붙는다
- 서버는 한 대다. web, api, chat-worker, mysql 네 컨테이너가 `docker compose` 로 함께 뜬다
- 웹과 API 는 도메인이 다르지만 같은 등록 도메인(`japkokorea.com`) 아래 있다. 그래서 리프레시 쿠키가 same-site 로 동작한다
- 브라우저는 지도와 경로를 Google 에 직접 요청한다. API 를 거치는 Google 호출은 모바일 앱용 장소 검색(`/api/maps`)뿐이다
- 상담 백엔드(카카오·LINE 채팅)는 별도 서비스다. 같은 DB 를 쓰고, 아직 로컬에서만 돈다

## 2. 저장소

| 저장소 | 내용 | 공개 |
|---|---|---|
| `JapkoKorea/newFront` | 웹(Next.js), Flutter 앱(`mobile/`, 보류) | 공개 |
| `JapkoKorea/japko-api` | API(FastAPI), 서버 배포 구성, DB 백업 | 공개 |
| `JapkoKorea/Backend` | 카카오·LINE 상담 백엔드 | 공개 |
| `JapkoKorea/Frontend` | 2025 구버전 웹. newFront 로 대체됨 | 비공개 |

## 3. 누가 무엇을 맡나

| | 웹 (newFront) | API (japko-api) |
|---|---|---|
| 화면 | 전부. 상품, 예약 3단계, 결제 안내, 예약 조회, 후기, 운영자 화면 | 없음 |
| 상품·코스 | 상품 정의(`src/products`), 코스 콘텐츠(`src/data`) | 코스 마스터 테이블과 `GET /api/courses`. 예약에는 상품 slug 만 저장 |
| 요금 계산 | 정본(`src/lib/pricing.js`). 화면에 보이는 금액 | 예약금 금액 결정, 상담 봇 답변용 요금표 사본 |
| 로그인 | 카카오 동의 화면으로 보내고 돌아온 코드를 API 에 넘김. 액세스 토큰을 메모리에 보관 | 코드 교환, 회원 생성, 토큰 발급, 리프레시 쿠키 회전 |
| 상태 | 고객이 보는 단계 표시(`src/lib/reservationStatus.js`) | 상태 전이 규칙, 결제 원장 |
| SEO | 메타데이터, 사이트맵, robots, `llms.txt`, 구조화 데이터 | 없음 |

## 4. 주요 흐름

### 로그인

```mermaid
sequenceDiagram
    participant B as 브라우저(web)
    participant K as 카카오
    participant A as api
    B->>K: 동의 화면으로 이동
    K-->>B: /login?code=...
    B->>A: POST /api/auth/kakao/callback (code)
    A->>K: 토큰 교환, 사용자 정보
    A-->>B: 액세스 토큰(30분) + Set-Cookie japko_refresh(httpOnly, 30일)
    Note over B: 액세스 토큰은 메모리에만 둔다
    B->>A: API 호출 (Authorization: Bearer)
    A-->>B: 401 (만료)
    B->>A: POST /api/auth/refresh (쿠키)
    A-->>B: 새 액세스 토큰 + 회전된 쿠키
```

- 웹의 `apiFetch`(`src/lib/api.js`)가 401 을 받으면 한 번 갱신하고 다시 보낸다
- 리프레시 토큰은 `auth_sessions` 에 저장하고 쓸 때마다 바꾼다. 이미 쓴 토큰이 다시 오면 그 세션을 끊는다
- 쿠키가 없는 방문자의 `/api/auth/refresh` 는 401 이 아니라 204 를 돌려준다
- 운영자는 `users.role = 'admin'` 으로 판별한다

### 예약과 결제

1. 웹: 코스 선택 → 경로·일정·조건 입력 → 예약자 정보 → `POST /api/reservations`
2. API: `reservations` 에 `pending` 으로 저장, 경로를 `reservation_route_points` 에 정규화, 운영자와 고객에게 메일
3. 결제는 두 가지다. 카드(토스)는 심사 전이라 꺼 두었다
   - 계좌이체: 웹이 `GET /api/payments/transfer-info` 로 계좌를 보여 주고, 손님이 입금 후 `POST /api/payments/declare`
   - 스마트스토어: 손님이 주문번호를 입력하면 API 가 네이버 커머스 API 로 대조한다
4. 운영자: 결제 확인(`/api/admin/reservations/{번호}/payment`), 배차 확인 후 확정(`.../status`)

예약 상태(`reservations.status`)와 결제 상태(`payment_status`)는 따로 움직인다.

| 예약 상태 | 뜻 | 다음 상태 |
|---|---|---|
| `pending` | 접수 완료 | confirmed, rejected, cancelled |
| `confirmed` | 확정 | completed, cancelled |
| `rejected` | 반려(배차 불가) | |
| `cancelled` | 취소 | |
| `completed` | 이용 완료 | |

손님 화면에는 두 상태를 합쳐 "예약 대기중 → 입금 확인중 → 예약 진행중 → 예약 확정" 으로 보여 준다.
변경·취소 요청은 `reservation_change_requests` 에 쌓이고 운영자가 처리한다. 환불 기준은 투어 5일 전이다.

### 상담

- 웹의 채팅 창이 4초마다 `GET /api/chat/messages` 로 새 메시지를 가져온다(폴링)
- 코드는 `chat/` 패키지에 모여 있다. 라우터(`routers/chat.py`, `routers/admin_chat.py`)와 워커는 `chat/service.py` 만 부른다
- 상담 봇(`chat/rule_bot.py`)이 요금·예약금·기한 같은 질문에 바로 답한다. LLM 을 쓰지 않고 정책 상수로 문장을 만든다. 응답기는 `chat/responder.py` 인터페이스 뒤에 있어서 나중에 에이전트로 바꿔 끼울 수 있다
- 고객 메시지는 `reply_state='pending'` 으로 저장되고, 봇 응답은 한 함수(`process_reply`)가 만든다. 서버에서는 `chat-worker` 가 대기 메시지를 집어 처리하고(`CHAT_REPLY_MODE=worker`), 로컬에서는 API 가 요청 안에서 바로 처리한다(`inline`)
- 봇이 못 답했거나 응답에 실패한 대화는 `conversations.needs_admin` 이 켜져 운영자 인박스(`/api/admin/conversations`) 맨 위로 간다. 운영자가 답하면 꺼진다

### 후기

이용 완료(`completed`)된 예약만 후기를 쓸 수 있다(`GET /api/reviews/eligibility/{번호}`).
후기는 예약한 상품에 붙고, 운영자가 숨기거나 네이버 스토어 후기를 옮겨 넣을 수 있다.

## 5. 데이터

MySQL 한 개(`japko_local`)를 API 와 상담 백엔드가 같이 쓴다. 테이블은 API 가 시작할 때 `CREATE TABLE IF NOT EXISTS` 로 만든다.
자세한 설계는 `DB_DESIGN.md`.

| 묶음 | 테이블 |
|---|---|
| 회원·세션 | `users`, `auth_identities`, `auth_sessions` |
| 카탈로그 | `courses`, `course_spots`, `course_seasons`, `course_images`, `spots` |
| 예약 | `reservations`, `reservation_route_points`, `reservation_status_history`, `reservation_change_requests`, `reservation_payments` |
| 상담 | `conversations`, `messages` |
| 후기 | `reviews`, `review_photos` |

- 시간은 시간대 없는 `NOW()` 로 저장한다. 그래서 모든 컨테이너를 `Asia/Seoul` 로 맞춘다
- 상담 백엔드와 같이 쓰므로 컬럼을 지우거나 이름을 바꾸지 않는다. 추가할 때는 NULL 또는 DEFAULT 를 둔다

## 6. 배포

아직 운영 서버는 없다. 아래는 정해 둔 구성이다(Oracle Cloud 무료 서버, 재고가 나면 생성).

```
서버(Oracle Cloud 오사카, ARM 2 OCPU / 12GB)
~/newFront     웹 저장소. compose 가 여기서 웹 이미지를 빌드한다
~/japko-api    이 저장소. docker-compose.yml, .env, backups/
```

| 컨테이너 | 포트 | 메모 |
|---|---|---|
| web | 127.0.0.1:3000 | `NEXT_PUBLIC_*` 는 빌드할 때 들어간다. 값을 바꾸면 `--build` 로 다시 빌드 |
| api | 127.0.0.1:8000 | `.env` 를 읽는다 |
| chat-worker | 없음 | api 와 같은 이미지. `python -m chat.worker` 로 상담 봇 응답을 만든다 |
| mysql | 127.0.0.1:3306 | 외부에 열지 않는다. 들여다볼 때는 SSH 터널 |

web 과 api 는 서버 안에만 열려 있다. 바깥에서 HTTPS 로 받아 둘로 넘기는 앞단은 아직 정하지 않았다.

배포, 백업, 업데이트 절차는 `DEPLOY.md`.

## 7. 처음 온 사람이 볼 곳

**프론트엔드**
- newFront 의 `README.md` → `CLAUDE.md` → `src/CLAUDE.md` → `src/components/CLAUDE.md`
- API 를 부를 때는 `src/lib/api.js` 를 거친다. 로그인 상태는 `useSession()`
- 요금·규정 문장은 `src/data/serviceFacts.js` 한 곳에서 만든다

**백엔드**
- 이 저장소의 `README.md` → `CLAUDE.md` → `routers/CLAUDE.md`
- 웹과 함께 고쳐야 하는 값 목록은 `CLAUDE.md` 의 "웹 저장소와 함께 고쳐야 하는 것"
- 띄운 뒤 http://localhost:5000/docs 에서 엔드포인트를 본다

**둘 다**
- API 응답 모양을 바꾸는 변경은 두 저장소를 같이 고친다. API 를 먼저 올리고(이전 모양도 받게), 웹을 그다음에 올린다
