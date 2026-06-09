# Plan: Frontend Upload Panel with Progress Polling (STORY-20)

## Summary

Complete the upload → chat loop by adding the missing pieces deferred from STORIES-10 and -11: a `GET /upload/status/{document_id}` polling endpoint, a `GET /upload/summary` endpoint for initial page-load state, the missing `chat_enabled:{user_id}` Redis-flag writer in the `process_pdf` Celery task, a new `task_id` column on the `Document` model with a corresponding Alembic migration, and the frontend `UploadPanel` + `UploadProgress` + `ChatEnabledContext` components that drive the chat-input lock/unlock. ~8 new files, 9 updates, 0 new deps, ~24 new tests.

## User Story

> As a logged-in user, I want to drag and drop my PDF into the sidebar and see real-time progress, so that I know exactly when the manual is ready to chat about and I can ask questions immediately.

## Metadata

| Field | Value |
|-------|-------|
| Type | NEW_CAPABILITY |
| Complexity | MEDIUM |
| Systems Affected | Backend (upload router, services, Celery task, models, migrations, tests); Frontend (components, lib, page) |
| Jira Issue | STORY-20 |

---

## Patterns to Follow

### Thin router, fat service
```python
# SOURCE: backend/app/routers/upload.py:13-49
@router.post("")
async def upload_pdf(file: UploadFile = File(...), ...):
    data = await file.read()
    try:
        pdf_validator.validate_size(len(data))
        result = pdf_validator.validate(data)
    except PdfValidationError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    try:
        accepted = await upload_service.accept_upload(...)
    except UploadServiceError as e:
        headers = {"Retry-After": str(e.retry_after)} if e.retry_after else None
        raise HTTPException(status_code=e.status_code, detail=e.message, headers=headers) from e
    return {...}
```

### Error class with `status_code` → `HTTPException`
```python
# SOURCE: backend/app/services/upload_service.py:17-27
class UploadServiceError(Exception):
    def __init__(self, message: str, status_code: int, retry_after: int | None = None) -> None:
        super().__init__(message); self.message = message
        self.status_code = status_code; self.retry_after = retry_after
```

### Celery result backend (already configured)
```python
# SOURCE: backend/celery_worker.py:13-17
app = Celery("rag_worker", broker=settings.redis_url, backend=_result_backend_url())
```
`AsyncResult(task_id).status` and `.info` read this. `result_expires=3600` is the staleness boundary.

### Celery `update_state` meta shape (input to status endpoint)
```python
# SOURCE: backend/app/workers/tasks.py:66-69, 79-87, 91-99, 122-131, 134-137, 153-162, 188-197, 227-230
self.update_state(state="PROGRESS", meta={"step": "parsing", "current": 1, "total": 5, ...})
```

### Document model — already has `status`, `minio_path`, `user_id`
```python
# SOURCE: backend/app/db/models.py:35-58
class Document(Base):
    id, user_id, filename, page_count, status, minio_path, created_at
```

### Chat-enabled flag (existing reader, missing writer)
```python
# SOURCE: backend/app/services/chat_service.py:48-49
async def check_chat_enabled(self, user_id: uuid.UUID) -> bool:
    return await redis_client.exists(f"chat_enabled:{user_id}")
```

### Auth.js v5 server-side cookie helper (re-used)
```ts
// SOURCE: frontend/lib/session.ts:15-22
export async function getSessionToken(): Promise<string | null> {
  const jar = await cookies();
  for (const name of COOKIE_NAMES) { /* authjs.session-token, etc. */ }
  return null;
}
```

### Client component with `"use client"`
```tsx
// SOURCE: frontend/components/Header.tsx:1-2
"use client";
import { signOut, useSession } from "next-auth/react";
```

### CopilotSidebar children slot (v2 render-function pattern)
```tsx
// SOURCE: frontend/components/ChatShell.tsx:14-16
<CopilotSidebar ...>
  {() => <ImageRenderer />}
</CopilotSidebar>
```

### Module-level lazy singleton (HMR-safe)
```ts
// SOURCE: frontend/lib/copilotkit/runtime.ts:4-13
let runtime: CopilotRuntime | undefined;
export function getCopilotRuntime(): CopilotRuntime {
  if (!runtime) { runtime = new CopilotRuntime({...}); }
  return runtime;
}
```

### Singleton service with module-level instance
```python
# SOURCE: backend/app/services/upload_service.py:138
upload_service = UploadService()
```

### `psycopg2-binary` already added (STORY-11) for sync engine in Celery
```python
# SOURCE: backend/app/workers/tasks.py:27-37
def _build_sync_engine() -> Engine: ...
```

### No code comments rule
Project-wide per AGENTS.md.

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `backend/app/services/upload_status_service.py` | CREATE | `UploadStatusService` (singleton) with `get_status()` + `get_summary()`; `UploadStatusError` (status_code only). |
| `backend/app/db/models.py` | UPDATE | Add `task_id: Mapped[str \| None] = mapped_column(String(255), nullable=True, index=True)` to `Document`. |
| `backend/alembic/versions/002_add_task_id_to_documents.py` | CREATE | `op.add_column("documents", sa.Column("task_id", sa.String(255), nullable=True))` + `op.create_index("ix_documents_task_id", "documents", ["task_id"])`. |
| `backend/app/services/upload_service.py` | UPDATE | Persist `task_id=str(async_result.id)` on the `Document` row at queue time. |
| `backend/app/workers/tasks.py` | UPDATE | Set `chat_enabled:{user_id}` Redis flag on success; clear on permanent failure. |
| `backend/app/services/redis_client.py` | UPDATE | Add `set_sync(key, value, ex=...)` and `delete_sync(key)` helpers using a lazily-initialized sync `redis.Redis` client (Celery prefork is sync). |
| `backend/app/routers/upload.py` | UPDATE | Add `GET /upload/status/{document_id}` and `GET /upload/summary`; map `UploadStatusError` → 400/403/404. |
| `backend/tests/conftest.py` | UPDATE | Add `mock_celery_result_backend` fixture + `mock_redis_sync` fixture. |
| `backend/tests/test_upload_status_service.py` | CREATE | 8 service unit tests. |
| `backend/tests/test_upload_router.py` | UPDATE | Add 6 status + 5 summary router tests. |
| `backend/tests/test_process_pdf.py` | UPDATE | Add 3 `chat_enabled` flag tests. |
| `backend/tests/test_redis_client.py` | UPDATE | Add 2 `set_sync`/`delete_sync` tests. |
| `frontend/lib/api-client.ts` | CREATE | `UploadStatus` + `UploadResponse` types; `uploadPdf()`, `getUploadStatus()`, `getUploadSummary()`; client-side cookie read for JWT. |
| `frontend/components/UploadPanel.tsx` | CREATE | Native HTML5 DnD zone + click-to-browse; client-side MIME/size validation; mounts `<UploadProgress />` on success. |
| `frontend/components/UploadProgress.tsx` | CREATE | `setInterval(2000)` polling with `useEffect` cleanup; 5-step progress bar; terminal-state callbacks. |
| `frontend/components/ChatEnabledContext.tsx` | CREATE | React context `{chatEnabled, setChatEnabled}`. |
| `frontend/components/ChatShell.tsx` | UPDATE | Mount `<UploadPanel />` before `<ImageRenderer />`; consume `useChatEnabled`; swap `chatInputPlaceholder` by flag. |
| `frontend/app/page.tsx` | UPDATE | Server-side fetch `getUploadSummary()`; wrap in `<ChatEnabledProvider>`. |
| `.agents/decisions/story-20-upload-panel-progress-polling.md` | CREATE | Postmortem (after implementation). |
| `.agents/reports/story-20-upload-panel-progress-polling-report.md` | CREATE | Completion report (after implementation). |

**Totals**: 8 new files, 9 updated files, ~24 new tests, 0 new deps, 0 new env vars.

---

## Tasks

### Task 1: Add `task_id` column to `Document` model + Alembic migration

- **File**: `backend/app/db/models.py` and `backend/alembic/versions/002_add_task_id_to_documents.py`
- **Action**: UPDATE + CREATE
- **Implement**: Add `task_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)` to `Document`. Migration adds the column nullable + creates `ix_documents_task_id` index. Backfill is `NULL` (legacy docs unaffected).
- **Mirror**: `backend/app/db/models.py:35-58` (existing `Document`).
- **Validate**: `cd backend && python -c "from app.db.models import Document; assert hasattr(Document, 'task_id'); print('OK')"`; `cd backend && alembic upgrade head` (needs running Postgres); tests use SQLite which auto-syncs.

### Task 2: Persist `task_id` on `Document` at queue time

- **File**: `backend/app/services/upload_service.py`
- **Action**: UPDATE
- **Implement**: At `accept_upload()`, capture `async_result.id` and assign to `document.task_id` before `session.flush()` / `session.commit()`.
- **Mirror**: `backend/app/services/upload_service.py:75-86` (existing `Document` construction).
- **Validate**: `cd backend && pytest tests/test_upload_service.py -v`

### Task 3: Add `set_sync` / `delete_sync` to `RedisClient`

- **File**: `backend/app/services/redis_client.py`
- **Action**: UPDATE
- **Implement**: Add a lazy-initialized `self._sync_client: redis.Redis | None` and `set_sync(key, value, ex=None)` / `delete_sync(key)` methods using `redis.Redis.from_url(settings.redis_url, decode_responses=True)`. Sync client uses the same `redis==5.x` package; the async and sync clients coexist with separate connection pools.
- **Mirror**: `backend/app/services/redis_client.py:31-34` (existing `_ensure_connected`).
- **Validate**: `cd backend && pytest tests/test_redis_client.py -v`

### Task 4: Implement `UploadStatusService` + `UploadSummaryService`

- **File**: `backend/app/services/upload_status_service.py`
- **Action**: CREATE
- **Implement**:
  - `class UploadStatusError(Exception)`: `__init__(self, message, status_code)` (no `retry_after`).
  - `class UploadStatusStep(BaseModel)`: `name: str; current: int; total: int; details: dict[str, Any] | None`.
  - `class UploadStatusResult(BaseModel)`: `document_id, task_id, filename, status, progress: UploadStatusStep | None, error: str | None, created_at: datetime`.
  - `class UploadSummary(BaseModel)`: `chat_enabled: bool; latest_document_id: str | None; latest_status: str | None; latest_filename: str | None`.
  - `class UploadStatusService`:
    - `async def get_status(self, *, document_id, user_id, session) -> UploadStatusResult`:
      1. `doc = await session.get(Document, document_id)`. If `None`: raise `UploadStatusError("Document not found", 404)`.
      2. If `doc.user_id != user_id`: raise `UploadStatusError("Not authorized", 403)`.
      3. If `doc.task_id is None`: skip Celery lookup; use `doc.status` directly.
      4. `result = await asyncio.to_thread(celery_app.AsyncResult, doc.task_id)`; `status = await asyncio.to_thread(lambda: result.status)`; `info = await asyncio.to_thread(lambda: result.info)`. (Celery result backend I/O is blocking.)
      5. **Merge order**:
         - If `celery_status in {"FAILURE"}` → `status="failed"`, `error=str(info)`.
         - Elif `celery_status in {"RETRY"}` → `status="retrying"`, `error=(info or {}).get("error")`.
         - Elif `celery_status == "PROGRESS"` and `isinstance(info, dict)` → `status=info["step"]`; build `UploadStatusStep` from `current`/`total` + extras.
         - Elif `celery_status in {"SUCCESS"}` → fall through to `doc.status`.
         - Else (PENDING/STARTED, or `info` not a dict): if `doc.status` is terminal (`completed`/`failed`) → use `doc.status`; else `status="queued"`.
    - `async def get_summary(self, *, user_id, session) -> UploadSummary`:
      - `doc = (await session.execute(select(Document).where(Document.user_id == user_id).order_by(Document.created_at.desc()).limit(1))).scalar_one_or_none()`.
      - `chat_enabled = await redis_client.exists(f"chat_enabled:{user_id}")`.
      - Return `UploadSummary(...)`.
  - Module singleton: `upload_status_service = UploadStatusService()`.
- **Mirror**: `backend/app/services/upload_service.py:138` (singleton); `backend/app/services/chat_service.py:48-49` (Redis flag pattern).
- **Validate**: `cd backend && python -c "from app.services.upload_status_service import upload_status_service; print('OK')"`

### Task 5: Wire `GET /upload/status/{document_id}` + `GET /upload/summary` routers

- **File**: `backend/app/routers/upload.py`
- **Action**: UPDATE (additive — preserve `POST /upload`)
- **Implement**:
  - New imports: `from app.services.upload_status_service import UploadStatusError, upload_status_service, UploadStatusResult, UploadSummary`.
  - `@router.get("/status/{document_id}", response_model=UploadStatusResult)`: UUID param, `current_user: User = Depends(get_current_user)`, `session: AsyncSession = Depends(get_session)`, call service, map `UploadStatusError` → `HTTPException(status_code, detail)`. Returns 400 on bad UUID via FastAPI's `UUID` validation.
  - `@router.get("/summary", response_model=UploadSummary)`: same deps, calls `upload_status_service.get_summary(...)`.
- **Mirror**: `backend/app/routers/upload.py:13-49` (existing `POST`).
- **Validate**: `cd backend && python -c "from app.main import app; print([r.path for r in app.routes if 'upload' in r.path])"` shows `/upload`, `/upload/status/{document_id}`, `/upload/summary`.

### Task 6: Set / clear `chat_enabled:{user_id}` flag in `process_pdf`

- **File**: `backend/app/workers/tasks.py`
- **Action**: UPDATE (additive)
- **Implement**:
  - After `doc.status = "completed"; session.commit()` (the happy path), add:
    ```python
    try:
        redis_client.set_sync(f"chat_enabled:{doc.user_id}", "1", ex=86400)
    except Exception as exc:
        logger.warning("Failed to set chat_enabled for user %s: %s", doc.user_id, exc)
    ```
  - In the `except Exception` branch, after the permanent-failure `failed_doc.status = "failed"; session.commit()` block, add:
    ```python
    try:
        redis_client.delete_sync(f"chat_enabled:{doc.user_id}")
    except Exception as exc:
        logger.warning("Failed to clear chat_enabled for user %s: %s", doc.user_id, exc)
    ```
- **Mirror**: `backend/app/workers/tasks.py:213-218` (existing `langfuse_monitor.record_task_error` graceful-degrade pattern).
- **Validate**: `cd backend && pytest tests/test_process_pdf.py -v`

### Task 7: Backend unit tests for `UploadStatusService`

- **File**: `backend/tests/test_upload_status_service.py`
- **Action**: CREATE
- **Implement** (uses `db_session`, `mock_celery_result_backend` fixture):
  - `class TestAuth`: 404 when document not found.
  - `class TestOwnership`: 403 when document owned by other user.
  - `class TestStatusMerging`:
    - `queued + PENDING` → `"queued"`.
    - `PROGRESS` with `{"step":"captioning_images","current":3,"total":5,"image_count":4,"captioned":2}` → `status="captioning_images"`, `progress.current=3`, `progress.total=5`, `progress.details.captioned=2`.
    - `RETRY` with `{"step":"retrying","error":"transient"}` → `status="retrying"`, `error="transient"`.
    - `FAILURE` with `info="Docling crashed"` → `status="failed"`, `error="Docling crashed"`.
    - `SUCCESS` + `doc.status="completed"` → `status="completed"`.
    - `PENDING` + `doc.status="completed"` → `status="completed"` (DB canonical, Celery result expired).
    - `task_id=NULL` + `doc.status="completed"` → `status="completed"`, no Celery call.
  - `class TestResultModel`: `filename`, `task_id`, `created_at` populated.
- **Validate**: `cd backend && pytest tests/test_upload_status_service.py -v`

### Task 8: Backend router tests for `GET /upload/status/...` + `GET /upload/summary`

- **File**: `backend/tests/test_upload_router.py`
- **Action**: UPDATE (additive — preserve all existing classes)
- **Implement**:
  - `class TestUploadStatus` (6 cases): 200 with progress, 404, 403, 401, 400 bad UUID, `task_id=NULL` graceful.
  - `class TestUploadSummary` (5 cases): 200 empty user, 200 with completed doc, 200 with failed doc, 200 with in-progress doc, 401 no token.
- **Validate**: `cd backend && pytest tests/test_upload_router.py -v`

### Task 9: Backend `process_pdf` tests for the new Redis flag writes

- **File**: `backend/tests/test_process_pdf.py`
- **Action**: UPDATE (additive)
- **Implement**: new `class TestChatEnabledFlag` (3 cases):
  - `test_sets_chat_enabled_on_happy_path`: assert `mock_redis.set_sync` called with correct key/value/ex.
  - `test_clears_chat_enabled_on_permanent_failure`: force `chunk_markdown` to throw; assert `mock_redis.delete_sync` called.
  - `test_redis_outage_does_not_fail_task`: mock `set_sync` to raise `ConnectionError`; assert task still succeeds.
- **Validate**: `cd backend && pytest tests/test_process_pdf.py -v`

### Task 10: Frontend `lib/api-client.ts` helpers

- **File**: `frontend/lib/api-client.ts`
- **Action**: CREATE
- **Implement**:
  - `UploadStatus`, `UploadResponse`, `UploadSummary` TypeScript types (match backend Pydantic shapes).
  - `class UploadError extends Error { constructor(public status: number, public detail: string) { super(detail); } }`.
  - `getBackendBaseUrl()`: env var with default `http://backend:8000`.
  - `getClientSessionToken()`: client-side cookie reader for the 4 `COOKIE_NAMES` (mirrors `lib/session.ts`).
  - `async function uploadPdf(file: File): Promise<UploadResponse>`: multipart POST.
  - `async function getUploadStatus(documentId: string): Promise<UploadStatus>`: GET.
  - `async function getUploadSummary(): Promise<UploadSummary>`: GET (server-only; uses `getSessionToken` from `@/lib/session`).
- **Mirror**: `frontend/lib/copilotkit/agent.ts:6-7` (env var pattern); `frontend/lib/session.ts:15-22` (cookie name list).
- **Validate**: `cd frontend && npx tsc --noEmit`

### Task 11: Frontend `UploadPanel` component

- **File**: `frontend/components/UploadPanel.tsx`
- **Action**: CREATE
- **Implement**: `"use client"`. Native HTML5 DnD: `onDragOver` / `onDragLeave` / `onDrop` on a `border-2 border-dashed` div. Click-to-browse fallback via hidden `<input type="file" accept="application/pdf">` triggered by a "Browse files" button. Client-side validation: MIME `application/pdf` only; size ≤ 100 MB. On success, set `inFlight = { file, documentId }` and render `<UploadProgress documentId={documentId} onCompleted={...} onFailed={...} />`. Error display.
- **Mirror**: `frontend/components/Header.tsx:1-2` (client component pattern).
- **Validate**: `cd frontend && npx tsc --noEmit`

### Task 12: Frontend `UploadProgress` component

- **File**: `frontend/components/UploadProgress.tsx`
- **Action**: CREATE
- **Implement**: `"use client"`. `useEffect` with `setInterval(2000)` polling `getUploadStatus(documentId)`. Stop on `completed` (calls `onCompleted()`) or `failed` (calls `onFailed(error)`). In-flight guard via `useRef` to prevent overlapping requests. Renders 5-step progress bar (queued, parsing, captioning, embedding, done) with the current step highlighted. Shows "Ready to chat" / "Upload failed — Try again" on terminal states.
- **Mirror**: `frontend/components/ImageRenderer.tsx:1-2` (client component, hook pattern).
- **Validate**: `cd frontend && npx tsc --noEmit`

### Task 13: Frontend `ChatEnabledContext`

- **File**: `frontend/components/ChatEnabledContext.tsx`
- **Action**: CREATE
- **Implement**: `"use client"`. `createContext` + `ChatEnabledProvider` (accepts `initial: boolean` prop) + `useChatEnabled()` hook. Throws if used outside provider.
- **Validate**: `cd frontend && npx tsc --noEmit`

### Task 14: Wire `ChatShell` to consume `chatEnabled`

- **File**: `frontend/components/ChatShell.tsx`
- **Action**: UPDATE
- **Implement**: Import `useChatEnabled` + `UploadPanel`. Replace children slot with `{() => (<><UploadPanel /><ImageRenderer /></>)}` (Fragment to mount both). Compute `chatInputPlaceholder` based on `chatEnabled`.
- **Mirror**: `frontend/components/ChatShell.tsx:14-16` (existing render-function slot).
- **Validate**: `cd frontend && npx tsc --noEmit && npm run build`

### Task 15: Update `app/page.tsx` to seed `chatEnabled`

- **File**: `frontend/app/page.tsx`
- **Action**: UPDATE
- **Implement**: Server-side `const summary = await getUploadSummary(); const initialChatEnabled = summary.chat_enabled;`. Wrap children in `<ChatEnabledProvider initial={initialChatEnabled}><ChatShell /></ChatEnabledProvider>`.
- **Mirror**: `frontend/app/page.tsx:5-7` (existing `auth()` + `redirect()`).
- **Validate**: `cd frontend && npx tsc --noEmit && npm run build`

### Task 16: End-to-end smoke validation

- **Action**: Validation
- **Implement**:
  1. `cd backend && pytest -v` — all existing + new tests pass (target ~84 total).
  2. `cd frontend && npx tsc --noEmit && npm run build` — TypeScript + production build.
  3. (Manual, deferred to VPS) `docker compose up -d` → `npm run start &; sleep 3` → browser flow: log in → drag PDF → see progress → "Ready to chat" → ask question → streamed answer with image.
- **Validate**: All checks pass.

### Task 17: Postmortem + report

- **File**: `.agents/decisions/story-20-upload-panel-progress-polling.md` and `.agents/reports/story-20-upload-panel-progress-polling-report.md`
- **Action**: CREATE (after implementation)
- **Implement**: Follow the template used by `.agents/decisions/story-19-…` and `.agents/reports/story-19-…`.

---

## Risks & Mitigations

| Risk | Mitigation |
|------|-----------|
| Celery `result_expires=3600` means after 1h, `AsyncResult` returns `PENDING` for completed tasks | Fall back to `doc.status` (Postgres) when Celery says PENDING but doc is terminal |
| Two polls in flight if `setInterval` fires before previous resolves | `useRef` guard to skip overlapping requests |
| `chat_enabled` Redis flag could be stale after `DELETE /documents/{id}` (STORY-21) | STORY-21 must clear the flag on last-doc-delete; noted as out-of-scope for STORY-20 |
| `task_id` column nullable → legacy docs have `task_id=NULL` | Status endpoint falls back to `doc.status` / returns graceful message when non-terminal |
| `getUploadSummary()` called from Server Component on every request | Cheap (indexed SELECT + Redis EXISTS); add `revalidate=30` later if needed |
| Native DnD `dataTransfer.files` may be `null` for non-file drags | Guard: `if (file) handleFile(file)` |
| `redis_client.set_sync` is new sync helper; error handling in Celery | Wrapped in `try/except` in the worker body; logged as warning, not propagated |

---

## Validation

```bash
# Backend
cd backend
pytest -v
python -c "from app.main import app; print(sorted([r.path for r in app.routes if 'upload' in r.path]))"

# Frontend
cd frontend
npx tsc --noEmit
npm run build

# Manual E2E (VPS):
docker compose up -d
npm run start &
sleep 3
curl -sS http://localhost:3000/api/copilotkit/info | jq  # regression: STORY-18
# Browser: log in → drag PDF → see progress → "Ready to chat" → ask question → streamed answer with image
```

---

## Acceptance Criteria

- [ ] `GET /upload/status/{document_id}` returns 200 with `{ status, progress, error, document_id, task_id, filename, created_at }`
- [ ] `GET /upload/status/{document_id}` returns 404 when the document does not exist
- [ ] `GET /upload/status/{document_id}` returns 403 when the document belongs to a different user
- [ ] `GET /upload/status/{document_id}` returns 401 when no JWT
- [ ] `GET /upload/summary` returns `{ chat_enabled, latest_document_id, latest_status, latest_filename }`
- [ ] `process_pdf` sets `chat_enabled:{user_id}` Redis flag on success (with 24h TTL)
- [ ] `process_pdf` clears `chat_enabled:{user_id}` Redis flag on permanent failure
- [ ] `task_id` column added to `Document` model + Alembic migration `002_add_task_id_to_documents.py`
- [ ] Drag-and-drop PDF into the sidebar starts an upload with progress
- [ ] Polling stops on `completed`/`failed`; user sees "Ready to chat" or "Upload failed — Try again"
- [ ] Chat input placeholder reflects `chatEnabled` state
- [ ] On `completed`, the page's `chatEnabled` lifts to `true` via the context
- [ ] All existing 60 backend tests pass; ≥ 24 new tests added
- [ ] `npx tsc --noEmit` passes
- [ ] `npm run build` succeeds
- [ ] No new top-level dependencies added
- [ ] No code comments in any new/modified file

---

## Deliberate Deferrals

- `GET /documents` listing + `DELETE /documents/{id}` + `POST /cleanup/all` → STORY-21
- Error toast / global error boundary → STORY-22
- Chat lock/unlock via SSE/WebSocket → post-MVP (2s polling is fine for 30s-5min processing)
- Adaptive polling intervals (2s → 5s after 30s) → post-MVP
- `react-dropzone` upgrade → post-MVP if edge-case handling becomes painful
- Upload cancel/abort → post-MVP
- Retry-with-same-document on `failed` → out of scope; user must re-upload
- Quota / rate-limit indicators in the upload panel → STORY-21
- Langfuse tracing on the upload status endpoint → STORY-23

---

## Plan Created

**File**: `.agents/plans/story-20-upload-panel-progress-polling.plan.md`

**Summary**: Closes the upload → chat loop by adding the deferred backend status/summary endpoints + `chat_enabled` Redis-flag writer + `task_id` column migration, plus the frontend `UploadPanel` / `UploadProgress` / `ChatEnabledContext` that drive the chat-input lock/unlock.

**Scope**:
- 8 files to CREATE (5 frontend, 3 backend, 1 alembic, 1 postmortem, 1 report)
- 9 files to UPDATE (3 backend services, 1 backend router, 1 Celery task, 1 model, 4 test files, 1 frontend page, 1 frontend shell)
- 17 sequential tasks
- ~24 new tests
- 0 new dependencies
- 0 new env vars

**Key Patterns**:
- Thin router / fat service + custom error class → `backend/app/routers/upload.py:13-49`, `backend/app/services/upload_service.py:17-27`
- Celery `update_state` meta shape → `backend/app/workers/tasks.py:66-230`
- CopilotKit v2 children slot (render function) → `frontend/components/ChatShell.tsx:14-16`
- Auth.js v5 cookie name list → `frontend/lib/session.ts:4-9`
- Module-level lazy singleton → `frontend/lib/copilotkit/runtime.ts:4-13`

**Next Step**: Review the plan. On approval, create the branch `feature/story-20-upload-panel-progress-polling` and begin Task 1.
