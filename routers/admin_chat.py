"""운영자 상담 인박스 API.

예약 관리(routers/admin.py)와 경로 접두어(/api/admin)는 같지만 파일을 나눴다.
권한은 get_current_admin 이 매 요청 DB 의 users.role 로 판정한다.
"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from chat import service
from chat.service import ChatError
from dependencies.auth import get_current_admin

router = APIRouter(prefix="/api/admin", tags=["admin", "chat"])


class AdminReplyPayload(BaseModel):
    body: str = Field(min_length=1, max_length=2000)


@router.get("/conversations")
def get_conversations(
    unanswered: bool = Query(False, description="답변이 필요한 대화만"),
    limit: int = Query(100, ge=1, le=500),
    current_admin: dict[str, Any] = Depends(get_current_admin),
):
    """상담 인박스 목록. unanswered / needsAdmin 의 뜻은 chat/service.py 참고."""
    return {"conversations": service.list_conversations_for_admin(only_unanswered=unanswered, limit=limit)}


@router.get("/conversations/{conversation_id}/messages")
def get_conversation_messages(
    conversation_id: str,
    after: int = Query(0, ge=0),
    current_admin: dict[str, Any] = Depends(get_current_admin),
):
    return {"messages": service.list_messages_for_admin(conversation_id, after)}


@router.post("/conversations/{conversation_id}/messages")
def reply_to_conversation(
    conversation_id: str,
    payload: AdminReplyPayload,
    current_admin: dict[str, Any] = Depends(get_current_admin),
):
    """운영자 답변. 고객 화면에는 폴링으로 곧 나타난다. 담당자 연결 표시는 꺼진다."""
    try:
        message = service.reply_as_admin(conversation_id, payload.body)
    except ChatError as error:
        raise HTTPException(status_code=error.status_code, detail=error.message) from error
    return {"message": message}
