"""채팅 테이블 생성과 컬럼 보강.

공유 DB(japko_local)에 테이블이 이미 있을 수 있어, 예약 서비스와 같은
'CREATE IF NOT EXISTS + 누락 컬럼만 ALTER' 방식을 따른다. 이미 있는 컬럼·인덱스
오류(1060, 1061)만 넘기고 나머지 오류는 그대로 올린다.
"""

import pymysql

from services.mysql_user_service import _connect

# 이미 있는 컬럼(1060), 이미 있는 인덱스(1061)
_ALREADY_EXISTS = {1060, 1061}


def _apply_idempotent(cursor, statements: list[str]) -> None:
    for ddl in statements:
        try:
            cursor.execute(ddl)
        except pymysql.err.OperationalError as error:
            if error.args and error.args[0] in _ALREADY_EXISTS:
                continue
            raise


def ensure_chat_tables() -> None:
    conn = _connect()
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id CHAR(36) NOT NULL,
                    user_id CHAR(36) NOT NULL,
                    channel VARCHAR(16) NOT NULL DEFAULT 'web',
                    reservation_number CHAR(36) NULL,
                    status VARCHAR(16) NOT NULL DEFAULT 'open',
                    needs_admin TINYINT(1) NOT NULL DEFAULT 0,
                    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
                    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
                    PRIMARY KEY (id),
                    KEY idx_conv_user_status (user_id, status, updated_at),
                    KEY idx_conv_reservation (reservation_number),
                    CONSTRAINT fk_conv_user FOREIGN KEY (user_id) REFERENCES users(id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
                """
            )
            _apply_idempotent(
                cursor,
                [
                    "ALTER TABLE conversations ADD COLUMN channel VARCHAR(16) NOT NULL DEFAULT 'web'",
                    "ALTER TABLE conversations ADD COLUMN reservation_number CHAR(36) NULL",
                    "ALTER TABLE conversations ADD COLUMN status VARCHAR(16) NOT NULL DEFAULT 'open'",
                    # 봇이 답하지 못해 담당자에게 넘긴 대화. 운영자가 답하면 0 으로 돌아간다.
                    "ALTER TABLE conversations ADD COLUMN needs_admin TINYINT(1) NOT NULL DEFAULT 0",
                ],
            )

            # reply_state 는 고객 메시지에만 쓴다. 봇 응답을 기다리는 동안 pending,
            # 누군가 집어 가면 working, 끝나면 done / failed. 운영자·봇 메시지는 NULL.
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
                    conversation_id CHAR(36) NOT NULL,
                    sender VARCHAR(16) NOT NULL,
                    body TEXT NOT NULL,
                    read_at DATETIME(6) NULL,
                    reply_state VARCHAR(16) NULL,
                    reply_attempts TINYINT UNSIGNED NOT NULL DEFAULT 0,
                    reply_claimed_at DATETIME(6) NULL,
                    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
                    PRIMARY KEY (id),
                    KEY idx_msg_conv_id (conversation_id, id),
                    KEY idx_msg_reply_state (reply_state, id),
                    CONSTRAINT fk_msg_conv FOREIGN KEY (conversation_id)
                        REFERENCES conversations(id) ON DELETE CASCADE
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
                """
            )
            _apply_idempotent(
                cursor,
                [
                    "ALTER TABLE messages ADD COLUMN read_at DATETIME(6) NULL",
                    "ALTER TABLE messages ADD COLUMN reply_state VARCHAR(16) NULL",
                    "ALTER TABLE messages ADD COLUMN reply_attempts TINYINT UNSIGNED NOT NULL DEFAULT 0",
                    "ALTER TABLE messages ADD COLUMN reply_claimed_at DATETIME(6) NULL",
                    "ALTER TABLE messages ADD INDEX idx_msg_reply_state (reply_state, id)",
                ],
            )
        conn.commit()
    finally:
        conn.close()
