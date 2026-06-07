# Plan: Build SSE Chat Endpoint with Context Assembly (STORY-16)

## Summary

Implement a `POST /chat` endpoint that accepts a user message, retrieves relevant text chunks and image captions from Qdrant, assembles them into context, streams a response from OpenRouter's vision LLM via SSE, and persists chat messages to PostgreSQL. The endpoint guards against users with no processed documents via a Redis `chat_enabled:{user_id}` flag.

## User Story

As a **user with processed documents**,
I want to **ask questions and receive streaming answers**,
So that **I can have a natural conversation about my uploaded manuals**.

## Metadata

| Field | Value |
|-------|-------|
| Type | NEW_CAPABILITY |
| Complexity | HIGH |
| Systems Affected | FastAPI router, Redis, Qdrant, OpenRouter, PostgreSQL, Langfuse |
| Jira Issue | STORY-16 |

---

## Patterns to Follow

### Router Structure
```python
# SOURCE: backend/app/routers/upload.py:10-50
router = APIRouter(prefix="/upload", tags=["upload"])

@router.post("")
async def upload_pdf(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    # ... catch service exceptions, raise HTTPException
```

### Error Handling
```python
# SOURCE: backend/app/services/upload_service.py:17-27
class UploadServiceError(Exception):
    def __init__(self, message: str, status_code: int, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.retry_after = retry_after

# SOURCE: backend/app/routers/upload.py:35-41
except UploadServiceError as e:
    headers = {"Retry-After": str(e.retry_after)} if e.retry_after else None
    raise HTTPException(status_code=e.status_code, detail=e.message, headers=headers) from e
```

### Redis Feature Flag Guard
```python
# SOURCE: backend/app/services/redis_client.py:58-61
async def exists(self, key: str) -> bool:
    client = self._ensure_connected()
    result = await client.exists(key)
    return bool(result)
```

### Retriever Usage
```python
# SOURCE: backend/app/services/retriever.py:25-54
class Retriever:
    async def search(self, query: str, user_id: uuid.UUID, top_k: int | None = None) -> list[RetrievalResult]:
        # Embeds query with EMBEDDING_PREFIX_QUERY, filters by user_id
```

### ChatMessage Model
```python
# SOURCE: backend/app/db/models.py:83-102
class ChatMessage(Base):
    __tablename__ = "chat_messages"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    sources_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
```

### Langfuse Error-Safe Pattern
```python
# SOURCE: backend/app/services/langfuse_monitor.py:37-65
def _ensure_connected(self) -> Langfuse | None:
    if not self._ready or self._client is None:
        return None
    return self._client

# All Langfuse calls wrapped in try/except so tracing never blocks main flow
```

### Test Patterns
```python
# SOURCE: backend/tests/test_upload_router.py:20-28
def _create_test_app(db_session: AsyncSession) -> FastAPI:
    app = FastAPI()
    async def _mock_session():
        yield db_session
    app.dependency_overrides[get_session] = _mock_session
    app.include_router(upload.router)
    return app

# SOURCE: backend/tests/test_upload_router.py:52-53
transport = ASGITransport(app=app)
async with AsyncClient(transport=transport, base_url="http://test") as client:
    response = await client.post("/upload", ...)
```

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `backend/app/routers/chat.py` | CREATE | SSE chat endpoint with streaming response |
| `backend/app/services/chat_service.py` | CREATE | Context assembly, OpenRouter streaming, message persistence |
| `backend/app/main.py` | UPDATE | Register chat router |
| `backend/tests/test_chat_router.py` | CREATE | Unit tests for chat endpoint |

---

## Tasks

Execute in order. Each task is atomic and verifiable.

### Task 1: Create Chat Service

- **File**: `backend/app/services/chat_service.py`
- **Action**: CREATE
- **Implement**:
  1. Define `ChatServiceError(Exception)` with `.message` and `.status_code` (mirror `UploadServiceError` at `backend/app/services/upload_service.py:17-27`)
  2. Define `ChatContextItem(BaseModel)` with `content: str`, `page_number: int`, `type: str`, `image_url: str | None`, `score: float` (mirror `RetrievalResult` at `backend/app/services/retriever.py:15-21`)
  3. Define `ChatService` class with methods:
     - `async def check_chat_enabled(self, user_id: uuid.UUID) -> bool` — calls `redis_client.exists(f"chat_enabled:{user_id}")`
     - `async def retrieve_context(self, query: str, user_id: uuid.UUID) -> list[RetrievalResult]` — calls `retriever.search(query, user_id)`
     - `def assemble_context(self, results: list[RetrievalResult]) -> tuple[str, list[dict]]` — separates text chunks from image captions, builds context string and sources list for persistence
     - `async def stream_llm_response(self, query: str, context_text: str, context_images: list[RetrievalResult]) -> AsyncGenerator[str, None]` — uses `httpx.AsyncClient` with `stream=True` to POST to OpenRouter `/chat/completions`, yields SSE text chunks. Model: `settings.openrouter_model_generation`. Message format: system prompt + user message with text context + image_url blocks for image results.
     - `async def persist_messages(self, session: AsyncSession, user_id: uuid.UUID, user_message: str, assistant_content: str, sources: list[dict]) -> None` — creates two `ChatMessage` rows (role="user" and role="assistant") with `sources_json=json.dumps(sources)` for assistant
  4. Create module-level singleton: `chat_service = ChatService()`
- **Mirror**: `backend/app/services/upload_service.py` for service pattern, `backend/app/services/image_captioner.py:63-99` for retry/backoff pattern on OpenRouter calls
- **Validate**: `python -c "from app.services.chat_service import chat_service; print('OK')"`

### Task 2: Create Chat Router

- **File**: `backend/app/routers/chat.py`
- **Action**: CREATE
- **Implement**:
  1. Define `ChatRequest(BaseModel)` with `message: str` and optional `session_id: str | None`
  2. Create `router = APIRouter(prefix="/chat", tags=["chat"])`
  3. Define `POST /chat` endpoint:
     - Dependencies: `current_user: User = Depends(get_current_user)`, `session: AsyncSession = Depends(get_session)`
     - Guard: `if not await chat_service.check_chat_enabled(current_user.id): raise HTTPException(403, "No processed documents found. Upload and wait for processing to complete before chatting.")`
     - Retrieve: `results = await chat_service.retrieve_context(request.message, current_user.id)`
     - Assemble: `context_text, sources = chat_service.assemble_context(results)`
     - Stream: Return `StreamingResponse(chat_service.stream_llm_response(...), media_type="text/event-stream")` with headers `{"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}`
     - Wrap in try/except `ChatServiceError` → raise `HTTPException`
  4. Background task: After streaming completes, persist messages to DB (use `BackgroundTasks` or handle in the generator's finally block)
- **Mirror**: `backend/app/routers/upload.py` for router pattern
- **Validate**: `python -c "from app.routers.chat import router; print('OK')"`

### Task 3: Register Chat Router in Main

- **File**: `backend/app/main.py`
- **Action**: UPDATE
- **Implement**:
  1. Add import: `from app.routers import chat`
  2. Add router registration: `app.include_router(chat.router)` (after upload router at line 44)
- **Mirror**: `backend/app/main.py:43-44` existing router registration
- **Validate**: `python -c "from app.main import app; print([r.path for r in app.routes])"`

### Task 4: Create Chat Router Tests

- **File**: `backend/tests/test_chat_router.py`
- **Action**: CREATE
- **Implement**:
  1. `_create_test_app()` factory (mirror `test_upload_router.py:20-28`)
  2. Test classes:
     - `TestChatAuth` — missing token → 401/422, invalid token → 401
     - `TestChatGuard` — no `chat_enabled` key in Redis → 403
     - `TestChatRetrieval` — mock retriever to return known results, verify context assembly
     - `TestChatStreaming` — mock OpenRouter response stream, verify SSE format and content
     - `TestChatPersistence` — verify `ChatMessage` rows created after successful chat
     - `TestChatErrorHandling` — OpenRouter failure → 502, empty query → 400
  3. Use `monkeypatch` to mock `chat_service.check_chat_enabled`, `chat_service.retrieve_context`, `chat_service.stream_llm_response`
  4. Use `AsyncClient` with `ASGITransport` (mirror `test_upload_router.py:52-53`)
  5. For streaming tests, collect SSE events from response and assert format
- **Mirror**: `backend/tests/test_upload_router.py` for test structure, `backend/tests/test_retriever.py` for async fixture patterns
- **Validate**: `cd backend && python -m pytest tests/test_chat_router.py -v`

---

## SSE Event Format

The chat endpoint should emit SSE events compatible with CopilotKit's AG-UI protocol (STORY-18 will consume these):

```
event: text_message_chunk
data: {"type": "TEXT_MESSAGE_CHUNK", "role": "assistant", "messageId": "msg-{uuid}", "delta": "To replace the air filter, first..."}

event: text_message_chunk
data: {"type": "TEXT_MESSAGE_CHUNK", "role": "assistant", "messageId": "msg-{uuid}", "delta": "...located behind the front panel."}
```

For image references in the response, emit tool call events:
```
event: tool_call_start
data: {"type": "TOOL_CALL_START", "name": "show_image", "id": "call-{uuid}"}

event: tool_call_args
data: {"type": "TOOL_CALL_ARGS", "id": "call-{uuid}", "args": {"url": "https://minio...", "caption": "Filter location diagram", "page": 7}}
```

---

## Context Assembly Strategy

Given `list[RetrievalResult]` from Qdrant:

1. **Separate** results into `text_chunks` (type="text") and `image_captions` (type="image_caption")
2. **Build text context**: Join text chunks with `\n\n---\n\n` separators, each prefixed with `[Page N]`
3. **Build image context**: For each image caption, include `[Image: {caption} (Page {page_number})]` in the text context
4. **LLM message construction**:
   - System prompt: "You are a helpful assistant answering questions based on the user's uploaded manual. Use the provided text and images to answer. Cite page numbers when possible. If the answer is not in the context, say so."
   - User message: `{context_text}\n\nQuestion: {user_query}`
   - For image results with presigned URLs: Add `{"type": "image_url", "image_url": {"url": presigned_url}}` blocks in the user message content array
5. **Sources for persistence**: `list[dict]` with `{content: str, page_number: int, type: str, image_url: str|None, score: float}`

---

## Risks

| Risk | Mitigation |
|------|------------|
| OpenRouter stream timeout or disconnect | Wrap streaming in try/except, yield error event, persist partial response |
| Large context exceeding token limit | Truncate context to ~4000 tokens (approx 16000 chars) before sending to LLM |
| Presigned URLs expire during chat | Generate fresh presigned URLs per request (15-min TTL is sufficient for single request) |
| Concurrent requests from same user | Each request is independent; no locking needed |
| Redis `chat_enabled` key not set after processing | This is set by the Celery worker in tasks.py; verify it exists in STORY-14 implementation |

---

## Validation

```bash
# Type check
cd frontend && npm run typecheck

# Lint
cd frontend && npm run lint

# Backend tests
cd backend && python -m pytest tests/test_chat_router.py -v

# All backend tests
cd backend && python -m pytest -v

# Manual verification
curl -X POST http://localhost:8000/chat \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"message": "How do I reset the device?"}'
```

---

## Acceptance Criteria

- [ ] `POST /chat` returns 403 if user has no processed documents (Redis guard)
- [ ] `POST /chat` returns 401 if no valid JWT token
- [ ] `POST /chat` returns SSE stream with text chunks for valid requests
- [ ] Context assembly includes both text chunks and image captions from Qdrant
- [ ] Image captions with presigned URLs are sent as `image_url` blocks to OpenRouter
- [ ] Chat messages (user + assistant) are persisted to PostgreSQL `chat_messages` table
- [ ] Sources are persisted in `sources_json` field of assistant message
- [ ] OpenRouter streaming errors are handled gracefully (502 response)
- [ ] Empty/whitespace query returns 400
- [ ] All tests pass
- [ ] Follows existing codebase patterns (router, service, error handling, testing)
