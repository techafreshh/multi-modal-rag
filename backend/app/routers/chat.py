import json
import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import StreamingResponse

from app.db.engine import get_session
from app.db.models import User
from app.dependencies import get_current_user
from app.errors import AppError, ErrorCode
from app.services.chat_service import ChatServiceError, chat_service
from app.services.langfuse_monitor import langfuse_monitor
from app.services.retriever import RetrievalResult

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/chat", tags=["chat"])


class ChatRequest(BaseModel):
    message: str
    session_id: str | None = None


def _format_text_chunk(delta: str, message_id: str) -> str:
    return (
        f"event: text_message_chunk\ndata: "
        + json.dumps(
            {
                "type": "TEXT_MESSAGE_CHUNK",
                "role": "assistant",
                "messageId": f"msg-{message_id}",
                "delta": delta,
            },
            ensure_ascii=False,
        )
        + "\n\n"
    )


def _format_tool_call(r: RetrievalResult, message_id: str) -> str:
    call_id = str(uuid.uuid4())
    result = (
        f"event: tool_call_start\ndata: "
        + json.dumps(
            {
                "type": "TOOL_CALL_START",
                "name": "show_image",
                "id": f"call-{call_id}",
            }
        )
        + "\n\n"
    )
    result += (
        f"event: tool_call_args\ndata: "
        + json.dumps(
            {
                "type": "TOOL_CALL_ARGS",
                "id": f"call-{call_id}",
                "args": {
                    "url": r.image_url,
                    "caption": r.content,
                    "page": r.page_number,
                },
            }
        )
        + "\n\n"
    )
    return result


def _format_error_event(detail: str, code: str | None = None, retry_after: int | None = None) -> str:
    return (
        f"event: error\ndata: "
        + json.dumps({"type": "ERROR", "detail": detail, "code": code, "retry_after": retry_after})
        + "\n\n"
    )


@router.post("")
async def chat_endpoint(
    request: ChatRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    if not request.message or not request.message.strip():
        raise AppError(ErrorCode.CHAT_MESSAGE_EMPTY, "Message cannot be empty", 400)

    if not await chat_service.check_chat_enabled(current_user.id):
        raise AppError(
            ErrorCode.CHAT_NOT_ENABLED,
            "No processed documents found. Upload and wait for processing to complete before chatting.",
            403,
        )

    trace_id = langfuse_monitor.start_trace(
        name="chat_request",
        user_id=str(current_user.id),
        session_id=request.session_id,
        input={"message": request.message},
    )

    results = await chat_service.retrieve_context(
        request.message, current_user.id, trace_id=trace_id
    )
    context_text, sources = chat_service.assemble_context(results)
    image_results_for_llm = [
        r for r in results if r.type == "image_caption"
    ]

    message_id = str(uuid.uuid4())

    async def event_stream():
        full_response = ""
        try:
            async for delta in chat_service.stream_llm_response(
                request.message, context_text, image_results_for_llm,
                user_id=str(current_user.id), trace_id=trace_id,
            ):
                full_response += delta
                yield _format_text_chunk(delta, message_id)
        except ChatServiceError as e:
            logger.exception("Chat streaming error")
            yield _format_error_event(
                "Failed to get response from AI model",
                code=e.code.value if hasattr(e, "code") else None,
                retry_after=e.retry_after if hasattr(e, "retry_after") else None,
            )
            return
        except Exception:
            logger.exception("Unexpected streaming error")
            yield _format_error_event(
                "An unexpected error occurred during streaming"
            )
            return
        finally:
            if full_response:
                try:
                    await chat_service.persist_messages(
                        session,
                        current_user.id,
                        request.message,
                        full_response,
                        sources,
                    )
                except Exception:
                    logger.exception("Failed to persist chat messages")

        for r in image_results_for_llm:
            if r.image_url:
                yield _format_tool_call(r, message_id)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
