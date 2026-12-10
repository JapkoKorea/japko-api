"""채팅 봇 응답 워커.

    python -m chat.worker

봇 응답을 만드는 대기 메시지를 집어 처리한다(CHAT_REPLY_MODE=worker 일 때 쓴다).
API 와 같은 이미지로 돌고, compose 에서는 chat-worker 서비스다.

여러 개를 띄워도 된다. 메시지를 집는 것은 조건부 UPDATE 라 한 메시지를 둘이 처리하지 않는다.
테이블은 API 가 시작할 때 만든다. 워커는 API 가 뜬 뒤에 시작한다(compose depends_on).
"""

import logging
import os
import signal
import time

from dotenv import load_dotenv

load_dotenv()

from chat import service  # noqa: E402  (.env 를 먼저 읽어야 DB 설정이 잡힌다)

logger = logging.getLogger("chat.worker")

IDLE_SECONDS = float(os.getenv("CHAT_WORKER_IDLE_SECONDS", "1.0"))
ERROR_BACKOFF_SECONDS = 5.0


def run() -> None:
    stopping = False

    def _stop(signum, _frame):
        nonlocal stopping
        logger.info("chat worker stopping (signal %s)", signum)
        stopping = True

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    logger.info("chat worker started (idle %.1fs)", IDLE_SECONDS)
    while not stopping:
        try:
            worked = service.process_next_pending()
        except Exception:
            # DB 가 잠깐 끊긴 경우 등. 죽지 않고 잠시 쉬었다 다시 본다.
            logger.exception("chat worker loop error")
            time.sleep(ERROR_BACKOFF_SECONDS)
            continue
        if not worked:
            time.sleep(IDLE_SECONDS)
    logger.info("chat worker stopped")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    run()
