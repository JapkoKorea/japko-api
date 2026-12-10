"""상담 채팅 API (고객용, 로그인 필요).

폴링 방식: 프론트가 GET /api/chat/messages?conversation_id=&after=<last_id> 를 주기 호출한다.
운영자 답변은 운영자 화면(routers/admin_chat.py)에서 같은 테이블에 기록되고, 이 폴링으로 나타난다.
봇 응답을 언제 만드는지는 chat/service.py 의 CHAT_REPLY_MODE 설명을 볼 것.
"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from chat import service
from chat.service import ChatError
from dependencies.auth import get_current_user

router = APIRouter(prefix="/api/chat", tags=["chat"])


class ConversationRequest(BaseModel):
    reservation_number: str | None = None


class ConversationResponse(BaseModel):
    id: str
    status: str
    reservationNumber: str | None = None


class MessageInput(BaseModel):
    conversation_id: str
    body: str = Field(min_length=1, max_length=2000)


def _user_id(current_user: dict[str, Any]) -> str:
    user_id = str(current_user.get("user_id") or "").strip()
    if not user_id:
        raise HTTPException(status_code=401, detail="토큰 사용자 정보가 올바르지 않습니다")
    return user_id


def _http_error(error: ChatError) -> HTTPException:
    return HTTPException(status_code=error.status_code, detail=error.message)


@router.post("/conversations", response_model=ConversationResponse)
def open_conversation(
    payload: ConversationRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> ConversationResponse:
    try:
        conversation = service.open_conversation(_user_id(current_user), payload.reservation_number)
    except ChatError as error:
        raise _http_error(error) from error
    return ConversationResponse(
        id=conversation["id"],
        status=conversation["status"],
        reservationNumber=conversation.get("reservationNumber"),
    )


@router.get("/messages")
def get_messages(
    conversation_id: str = Query(...),
    after: int = Query(0, ge=0),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, list[dict[str, Any]]]:
    return {"messages": service.list_user_messages(conversation_id, _user_id(current_user), after)}


@router.post("/messages")
def post_message(
    payload: MessageInput,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """고객 메시지 저장. botMessage 는 inline 모드에서만 채워지고, worker 모드에서는 폴링으로 온다."""
    try:
        return service.send_user_message(payload.conversation_id, _user_id(current_user), payload.body)
    except ChatError as error:
        raise _http_error(error) from error
