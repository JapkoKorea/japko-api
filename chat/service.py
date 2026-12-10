"""채팅 유스케이스.

라우터와 워커는 이 모듈만 부른다. 트랜잭션은 여기서 열고 닫는다.

봇 응답 흐름
    1. 고객 메시지를 reply_state='pending' 으로 저장한다(send_user_message).
    2. process_reply 가 그 메시지를 집어(working) 응답기로 답을 만들고,
       봇 메시지를 남긴 뒤 done 으로 표시한다.
    3. 응답기가 실패하거나 시도가 MAX_REPLY_ATTEMPTS 를 넘으면 failed 로 두고
       대화에 needs_admin 을 켠다. 고객 메시지가 답 없이 묻히지 않게 하기 위해서다.

process_reply 를 누가 부르는지는 CHAT_REPLY_MODE 로 정한다.
    inline  API 가 요청 안에서 바로 부른다. 워커 없이 돈다(로컬 개발 기본값).
    worker  API 는 저장만 하고, chat/worker.py 가 대기 메시지를 집어 간다.
            응답이 느린 응답기(LLM)를 붙일 때 쓴다. 고객 화면은 폴링으로 받는다.
두 방식 모두 같은 함수를 지나므로 동작이 갈리지 않는다.
"""

import logging
import os
import uuid
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator

from chat import repository as repo
from chat.responder import ReplyContext, get_responder
from services.mysql_user_service import _connect

logger = logging.getLogger("chat")

MAX_REPLY_ATTEMPTS = 3
# working 으로 이만큼 멈춰 있으면 처리하던 프로세스가 죽은 것으로 보고 다시 집는다.
# 응답기가 이보다 오래 걸리면 같은 메시지를 두 번 처리할 수 있으니 넉넉히 둔다.
REPLY_STALE_SECONDS = int(os.getenv("CHAT_REPLY_STALE_SECONDS", "120"))


class ChatError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def reply_mode() -> str:
    mode = os.getenv("CHAT_REPLY_MODE", "inline").strip().lower()
    return mode if mode in {"inline", "worker"} else "inline"


@contextmanager
def _transaction() -> Iterator[Any]:
    conn = _connect()
    try:
        with conn.cursor() as cursor:
            yield cursor
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 응답 모양
# ---------------------------------------------------------------------------

def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


def serialize_conversation(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "userId": row["user_id"],
        "channel": row.get("channel", "web"),
        "reservationNumber": row.get("reservation_number"),
        "status": row.get("status", "open"),
        "needsAdmin": bool(row.get("needs_admin")),
        # 문의가 들어온 시각과 마지막 대화 시각. 무엇부터 볼지 정하는 기준이다.
        "createdAt": _iso(row.get("created_at")),
        "updatedAt": _iso(row.get("updated_at")),
        "lastMessageAt": _iso(row.get("last_message_at")),
    }


def serialize_message(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "conversationId": row["conversation_id"],
        "sender": row["sender"],
        "body": row["body"],
        "createdAt": _iso(row.get("created_at")),
    }


# ---------------------------------------------------------------------------
# 고객
# ---------------------------------------------------------------------------

def open_conversation(user_id: str, reservation_number: str | None = None) -> dict[str, Any]:
    """고객의 열린 대화를 돌려주거나 새로 만든다.

    예약번호를 붙이면 그 예약이 이 고객의 것인지 먼저 확인한다. 나중에 봇이
    '이 대화의 예약'을 조회할 때 남의 예약에 닿지 않게 하기 위해서다.
    """
    reservation_number = (reservation_number or "").strip() or None
    with _transaction() as cursor:
        if reservation_number and not repo.reservation_owned_by(cursor, reservation_number, user_id):
            raise ChatError("예약을 찾을 수 없습니다", status_code=404)

        row = repo.find_open_conversation(cursor, user_id, reservation_number)
        if row is None:
            conversation_id = str(uuid.uuid4())
            repo.insert_conversation(cursor, conversation_id, user_id, reservation_number)
            row = repo.get_conversation(cursor, conversation_id)
    return serialize_conversation(row)


def list_user_messages(conversation_id: str, user_id: str, after_id: int = 0) -> list[dict[str, Any]]:
    """폴링용. 남의 대화면 빈 목록이다."""
    with _transaction() as cursor:
        if not repo.conversation_owned_by(cursor, conversation_id, user_id):
            return []
        rows = repo.list_messages_after(cursor, conversation_id, after_id)
    return [serialize_message(row) for row in rows]


def send_user_message(conversation_id: str, user_id: str, body: str) -> dict[str, Any]:
    """고객 메시지를 저장하고, inline 모드면 봇 응답까지 만든다.

    반환: {"message": 고객 메시지, "botMessage": 봇 메시지 또는 None, "needsAdmin": bool}
    봇 응답이 실패해도 고객 메시지는 이미 저장됐으므로 오류로 돌려주지 않는다.
    """
    body = (body or "").strip()
    if not body:
        raise ChatError("메시지를 입력해 주세요", status_code=400)

    with _transaction() as cursor:
        if not repo.conversation_owned_by(cursor, conversation_id, user_id):
            raise ChatError("대화를 찾을 수 없습니다", status_code=404)
        message_id = repo.insert_message(cursor, conversation_id, "user", body, reply_state="pending")
        repo.touch_conversation(cursor, conversation_id)
        message = repo.get_message(cursor, message_id)

    result: dict[str, Any] = {
        "message": serialize_message(message),
        "botMessage": None,
        "needsAdmin": False,
    }
    if reply_mode() == "inline":
        outcome = process_reply(message_id)
        if outcome is not None:
            result["botMessage"] = outcome["botMessage"]
            result["needsAdmin"] = outcome["needsAdmin"]
    return result


# ---------------------------------------------------------------------------
# 봇 응답 (API inline 과 워커가 함께 쓰는 한 경로)
# ---------------------------------------------------------------------------

def _mark_failed(message_id: int, conversation_id: str) -> None:
    with _transaction() as cursor:
        repo.finish_reply(cursor, message_id, "failed")
        repo.set_needs_admin(cursor, conversation_id, True)
        repo.touch_conversation(cursor, conversation_id)


def process_reply(message_id: int) -> dict[str, Any] | None:
    """고객 메시지 하나에 봇 응답을 단다.

    다른 프로세스가 먼저 집었으면 None. 응답을 만들지 못했으면 failed 로 두고 None.
    성공하면 {"botMessage": ..., "needsAdmin": bool}.
    """
    with _transaction() as cursor:
        if not repo.claim_message(cursor, message_id, REPLY_STALE_SECONDS):
            return None
        message = repo.get_message(cursor, message_id)
        conversation = repo.get_conversation(cursor, message["conversation_id"])

    conversation_id = message["conversation_id"]
    if conversation is None:
        # 대화가 지워졌으면 메시지도 같이 지워진다(ON DELETE CASCADE). 여기 올 일은 거의 없다.
        return None

    if int(message.get("reply_attempts") or 0) > MAX_REPLY_ATTEMPTS:
        logger.warning("chat reply gave up: message_id=%s attempts=%s", message_id, message.get("reply_attempts"))
        _mark_failed(message_id, conversation_id)
        return None

    context = ReplyContext(
        conversation_id=conversation_id,
        user_id=conversation["user_id"],
        reservation_number=conversation.get("reservation_number"),
        text=message["body"],
    )
    try:
        reply = get_responder().reply(context)
    except Exception:
        # 고객 메시지 본문은 개인정보가 섞일 수 있어 로그에 남기지 않는다.
        logger.exception("chat responder failed: message_id=%s", message_id)
        _mark_failed(message_id, conversation_id)
        return None

    with _transaction() as cursor:
        bot_id = repo.insert_message(cursor, conversation_id, "bot", reply.text)
        repo.finish_reply(cursor, message_id, "done")
        # 봇은 담당자 연결을 켜기만 한다. 끄는 것은 운영자 답변뿐이다.
        # 앞서 넘긴 문의가 남아 있는데 다음 질문에 봇이 답했다고 표시가 꺼지면 안 된다.
        if reply.needs_admin:
            repo.set_needs_admin(cursor, conversation_id, True)
        repo.touch_conversation(cursor, conversation_id)
        bot_row = repo.get_message(cursor, bot_id)

    return {"botMessage": serialize_message(bot_row), "needsAdmin": reply.needs_admin}


def process_next_pending() -> bool:
    """대기 중인 고객 메시지 하나를 처리한다. 처리할 게 있었으면 True (워커용)."""
    with _transaction() as cursor:
        message_id = repo.find_claimable_message_id(cursor, REPLY_STALE_SECONDS)
    if message_id is None:
        return False
    process_reply(message_id)
    return True


# ---------------------------------------------------------------------------
# 운영자
# ---------------------------------------------------------------------------

def list_conversations_for_admin(only_unanswered: bool = False, limit: int = 100) -> list[dict[str, Any]]:
    """운영자 인박스 목록.

    unanswered: 마지막 고객 메시지 이후 운영자 답변이 없다. 봇 응답은 답변으로 치지 않는다.
    needsAdmin: 봇이 답하지 못해 담당자에게 넘긴 대화. unanswered 보다 먼저 봐야 한다.
    """
    with _transaction() as cursor:
        rows = repo.list_conversations_for_admin(cursor, limit)

    result = []
    for row in rows:
        unanswered = (row.get("last_user_id") or 0) > (row.get("last_admin_id") or 0)
        if only_unanswered and not unanswered:
            continue
        item = serialize_conversation(row)
        item.update(
            {
                "userDisplayName": row.get("user_display_name"),
                "lastBody": row.get("last_body"),
                "lastSender": row.get("last_sender"),
                "messageCount": row.get("message_count"),
                "unanswered": unanswered,
            }
        )
        result.append(item)
    return result


def list_messages_for_admin(conversation_id: str, after_id: int = 0) -> list[dict[str, Any]]:
    """운영자는 소유자 확인 없이 본다(권한은 라우터의 get_current_admin 이 검사)."""
    with _transaction() as cursor:
        rows = repo.list_messages_after(cursor, conversation_id, after_id, limit=1000)
    return [serialize_message(row) for row in rows]


def reply_as_admin(conversation_id: str, body: str) -> dict[str, Any]:
    """운영자 답변을 남기고 담당자 연결 표시를 끈다."""
    body = (body or "").strip()
    if not body:
        raise ChatError("답변을 입력해 주세요", status_code=400)

    with _transaction() as cursor:
        if repo.get_conversation(cursor, conversation_id) is None:
            raise ChatError("대화를 찾을 수 없습니다", status_code=404)
        message_id = repo.insert_message(cursor, conversation_id, "admin", body)
        repo.set_needs_admin(cursor, conversation_id, False)
        repo.touch_conversation(cursor, conversation_id)
        row = repo.get_message(cursor, message_id)
    return serialize_message(row)
