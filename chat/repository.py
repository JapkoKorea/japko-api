"""채팅 SQL.

모든 함수는 열린 커서를 받아 쓰고 커밋하지 않는다. 트랜잭션 경계는 service 가 정한다.
행(dict)을 그대로 돌려주며, API 응답 모양으로 바꾸는 일도 service 가 한다.

메시지 폴링은 AUTO_INCREMENT `id`를 커서로 쓴다 (GET ...?after=<last_id>).
"""

from typing import Any

Row = dict[str, Any]


# ---------------------------------------------------------------------------
# 대화
# ---------------------------------------------------------------------------

def find_open_conversation(cursor, user_id: str, reservation_number: str | None) -> Row | None:
    cursor.execute(
        """
        SELECT * FROM conversations
        WHERE user_id = %s AND status = 'open'
          AND (%s IS NULL OR reservation_number <=> %s)
        ORDER BY updated_at DESC
        LIMIT 1
        """,
        (user_id, reservation_number, reservation_number),
    )
    return cursor.fetchone()


def insert_conversation(
    cursor, conversation_id: str, user_id: str, reservation_number: str | None
) -> None:
    cursor.execute(
        """
        INSERT INTO conversations (id, user_id, channel, reservation_number, status)
        VALUES (%s, %s, 'web', %s, 'open')
        """,
        (conversation_id, user_id, reservation_number),
    )


def get_conversation(cursor, conversation_id: str) -> Row | None:
    cursor.execute("SELECT * FROM conversations WHERE id = %s LIMIT 1", (conversation_id,))
    return cursor.fetchone()


def conversation_owned_by(cursor, conversation_id: str, user_id: str) -> bool:
    cursor.execute(
        "SELECT id FROM conversations WHERE id = %s AND user_id = %s LIMIT 1",
        (conversation_id, user_id),
    )
    return cursor.fetchone() is not None


def reservation_owned_by(cursor, reservation_number: str, user_id: str) -> bool:
    cursor.execute(
        "SELECT reservation_number FROM reservations WHERE reservation_number = %s AND user_id = %s LIMIT 1",
        (reservation_number, user_id),
    )
    return cursor.fetchone() is not None


def touch_conversation(cursor, conversation_id: str) -> None:
    """정렬·미답변 판정에 쓰는 updated_at 을 갱신한다."""
    cursor.execute(
        "UPDATE conversations SET updated_at = CURRENT_TIMESTAMP(6) WHERE id = %s",
        (conversation_id,),
    )


def set_needs_admin(cursor, conversation_id: str, value: bool) -> None:
    cursor.execute(
        "UPDATE conversations SET needs_admin = %s WHERE id = %s",
        (1 if value else 0, conversation_id),
    )


def list_conversations_for_admin(cursor, limit: int) -> list[Row]:
    cursor.execute(
        """
        SELECT c.id, c.user_id, c.channel, c.reservation_number, c.status, c.needs_admin,
               c.created_at, c.updated_at,
               u.display_name AS user_display_name,
               (SELECT body FROM messages m WHERE m.conversation_id = c.id
                 ORDER BY m.id DESC LIMIT 1) AS last_body,
               (SELECT sender FROM messages m WHERE m.conversation_id = c.id
                 ORDER BY m.id DESC LIMIT 1) AS last_sender,
               (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count,
               (SELECT MAX(m.created_at) FROM messages m
                 WHERE m.conversation_id = c.id) AS last_message_at,
               (SELECT MAX(m.id) FROM messages m
                 WHERE m.conversation_id = c.id AND m.sender = 'user') AS last_user_id,
               (SELECT MAX(m.id) FROM messages m
                 WHERE m.conversation_id = c.id AND m.sender = 'admin') AS last_admin_id
        FROM conversations c
        JOIN users u ON u.id = c.user_id
        ORDER BY c.updated_at DESC
        LIMIT %s
        """,
        (int(limit),),
    )
    return list(cursor.fetchall())


# ---------------------------------------------------------------------------
# 메시지
# ---------------------------------------------------------------------------

def insert_message(
    cursor,
    conversation_id: str,
    sender: str,
    body: str,
    reply_state: str | None = None,
) -> int:
    cursor.execute(
        "INSERT INTO messages (conversation_id, sender, body, reply_state) VALUES (%s, %s, %s, %s)",
        (conversation_id, sender, body, reply_state),
    )
    return int(cursor.lastrowid)


def get_message(cursor, message_id: int) -> Row | None:
    cursor.execute("SELECT * FROM messages WHERE id = %s", (message_id,))
    return cursor.fetchone()


def list_messages_after(cursor, conversation_id: str, after_id: int, limit: int = 200) -> list[Row]:
    cursor.execute(
        """
        SELECT * FROM messages
        WHERE conversation_id = %s AND id > %s
        ORDER BY id ASC
        LIMIT %s
        """,
        (conversation_id, int(after_id), int(limit)),
    )
    return list(cursor.fetchall())


# ---------------------------------------------------------------------------
# 봇 응답 대기열
#
# 고객 메시지 행 자체가 대기열이다. 집어 가는 것은 조건부 UPDATE 한 번으로 한다.
# 영향받은 행이 1이면 내가 가져간 것이고 0이면 다른 쪽이 먼저 가져간 것이다.
# working 인 채로 오래 멈춘 행(프로세스가 죽은 경우)은 다시 집을 수 있다.
# ---------------------------------------------------------------------------

_CLAIMABLE = """
    (reply_state = 'pending'
     OR (reply_state = 'working'
         AND reply_claimed_at < NOW(6) - INTERVAL %s SECOND))
"""


def find_claimable_message_id(cursor, stale_seconds: int) -> int | None:
    cursor.execute(
        f"SELECT id FROM messages WHERE {_CLAIMABLE} ORDER BY id ASC LIMIT 1",
        (int(stale_seconds),),
    )
    row = cursor.fetchone()
    return int(row["id"]) if row else None


def claim_message(cursor, message_id: int, stale_seconds: int) -> bool:
    cursor.execute(
        f"""
        UPDATE messages
        SET reply_state = 'working',
            reply_claimed_at = NOW(6),
            reply_attempts = reply_attempts + 1
        WHERE id = %s AND {_CLAIMABLE}
        """,
        (message_id, int(stale_seconds)),
    )
    return cursor.rowcount == 1


def finish_reply(cursor, message_id: int, state: str) -> None:
    cursor.execute(
        "UPDATE messages SET reply_state = %s WHERE id = %s",
        (state, message_id),
    )
