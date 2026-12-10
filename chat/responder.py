"""응답기 — 고객 메시지 하나에 대한 답을 만든다.

service 는 이 인터페이스만 안다. 지금은 규칙 봇(rule_bot) 하나뿐이고,
LLM 에이전트를 붙일 때 같은 인터페이스로 구현해 get_responder 에서 고른다.

ReplyContext 의 user_id·reservation_number 는 서버가 대화 행에서 읽은 값이다.
응답기(나중에는 LLM)가 넘겨받은 값으로 다른 사용자의 데이터에 닿지 않게,
조회 범위는 항상 이 값으로 정한다.
"""

from dataclasses import dataclass
from typing import Protocol

from chat.rule_bot import build_reply


@dataclass(frozen=True)
class ReplyContext:
    conversation_id: str
    user_id: str
    reservation_number: str | None
    text: str


@dataclass(frozen=True)
class Reply:
    text: str
    # True 면 담당자가 봐야 하는 문의다. 대화에 표시가 남고 운영자 인박스 맨 위로 간다.
    needs_admin: bool
    topic: str | None = None


class Responder(Protocol):
    def reply(self, context: ReplyContext) -> Reply: ...


class RuleResponder:
    """정책 상수로 답하는 규칙 봇. LLM 을 쓰지 않는다."""

    def reply(self, context: ReplyContext) -> Reply:
        result = build_reply(context.text)
        return Reply(
            text=result["reply"],
            needs_admin=bool(result["needs_admin"]),
            topic=result.get("topic"),
        )


def get_responder() -> Responder:
    return RuleResponder()
