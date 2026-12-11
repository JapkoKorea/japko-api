# japko-api

잽코 택시투어(`japkokorea.com`)의 API 서버와 서버 배포 구성.

- 웹 화면: 별도 저장소 [JapkoKorea/newFront](https://github.com/JapkoKorea/newFront)
- 전체 구조: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- 작업 규칙: [CLAUDE.md](CLAUDE.md)

## 이 저장소가 하는 일

- 카카오 로그인과 세션(액세스 토큰 + httpOnly 리프레시 쿠키)
- 예약 생성·조회·취소·변경 요청
- 결제: 계좌이체 입금 신고, 네이버 스마트스토어 주문 자동 확인
- 후기, 상담 채팅과 상담 봇
- 운영자 API(예약 확정·반려, 결제 확인, 상담 인박스, 후기 관리)
- 예약 알림 메일
- 서버 한 대 배포: `docker-compose.yml`(웹 + API + 상담 봇 워커 + MySQL), DB 백업·복구. 아직 운영 서버는 없고, 바깥에서 HTTPS 를 받는 앞단도 정하지 않았다(`docs/DEPLOY.md`)

## 처음 실행하기

준비물: Python 3.13, [uv](https://docs.astral.sh/uv/), MySQL 8.

```bash
cp .env.example .env    # 값은 담당자에게 따로 받는다. 커밋 금지
uv sync
uv run python main.py   # http://localhost:5000
```

- `.env` 의 `MYSQL_DATABASE`(기본 `japko_local`)로 빈 DB 를 만들어 두면 처음 뜰 때 테이블과 코스 시드가 들어간다
- 운영 데이터가 필요하면 덤프를 받아 넣는다: `gunzip -c 덤프.sql.gz | mysql -u root -p japko_local`
- CORS 는 기본으로 `http://localhost:3000` 만 허용한다. 웹은 newFront 를 3000 으로 띄운다
- 상담 봇은 로컬에서 워커 없이 API 요청 안에서 바로 답한다(`CHAT_REPLY_MODE=inline`, 기본값). 서버에서는 `chat-worker` 가 답한다
- 카카오 로그인을 시험하려면 `KAKAO_*` 값과, 카카오 개발자 콘솔의 Redirect URI `http://localhost:3000/login` 이 필요하다

API 문서는 서버를 띄운 뒤 http://localhost:5000/docs 에서 본다.

## 작업 규칙

- `main` 은 보호된다. 브랜치(`feat/…`, `fix/…`)에서 작업한다
- 커밋 메시지: `<type>: <설명>` — `feat` `fix` `refactor` `docs` `style` `test`
- 라우터는 얇게, 로직은 `services/`(상담 채팅은 `chat/service.py`). 요청·응답은 Pydantic 모델
- 응답 모양을 바꾸면 웹(newFront)의 호출부도 같이 고친다. 함께 고칠 곳 목록은 `CLAUDE.md`
- DB 는 상담 백엔드(JapkoKorea/Backend)와 같이 쓴다. 컬럼을 지우거나 이름을 바꾸지 말고, 추가할 때는 NULL 또는 DEFAULT 를 둔다

## 폴더

```
main.py              앱 생성, CORS, 라우터 등록, 시작할 때 테이블 생성
routers/             엔드포인트 (auth, reservations, payments, reviews, chat, admin, admin_chat, courses, maps, seo)
services/            비즈니스 로직과 DB 작업
chat/                상담 채팅과 상담 봇, 봇 응답 워커
dependencies/        인증(JWT 검증, 운영자 판별)
scripts/             DB 백업·복구(서버용), 일회성 스크립트
docs/                설계·기획·배포 문서
docker-compose.yml   서버 배포 구성
```

## 문서

| 문서 | 내용 |
|---|---|
| `docs/ARCHITECTURE.md` | 전체 구조, 요청 흐름, 데이터, 배포 |
| `docs/DEPLOY.md` | Oracle 서버 배포, 백업, 업데이트, 검색엔진 등록 |
| `docs/DB_DESIGN.md` | 테이블 설계 |
| `docs/PAYMENT_CHANNELS.md` | 계좌이체·스마트스토어 확인 흐름 |
| `docs/RESERVATION_CHANGE_PLAN.md` | 예약 변경·취소·환불 |
| `docs/CHAT_PLAN.md`, `docs/SUPPORT_BOT_PLAN.md` | 상담 채팅과 상담 봇 |
| `docs/PLAN_REVIEW.md` | 전문가 5명 검토 종합: 먼저 할 일, 기획에서 바꿀 것, 실행 순서 |
| `docs/AGENT_PLAN.md` | 에이전트·자동화 전체 기획(배차·상담·알림, 자율 단계, ML 시기) |
| `docs/KAKAO_INQUIRY_ANALYSIS.md` | 카카오톡 채널 문의 분석 계획(지난 대화 배치 분석 → 상담톡 자동 수집) |
| `docs/TODO_ADMIN_QUOTE.md` | 송영 견적 관리(미구현) |

요금·예약금 정책 원문은 웹 저장소의 `docs/PRICING_DEPOSIT_POLICY.md` 에 있다.
