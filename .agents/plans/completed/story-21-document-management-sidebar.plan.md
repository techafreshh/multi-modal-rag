# Plan: Document Management Sidebar with Quota Indicators (STORY-21)

## Summary

Add a document management sidebar that lets users view their uploaded documents, see quota/rate-limit usage, and delete documents with full cleanup (Qdrant vectors, MinIO objects, PostgreSQL rows). Requires three new backend endpoints (`GET /documents`, `DELETE /documents/{doc_id}`, `POST /cleanup/all`), a new `DocumentService` for cleanup orchestration, a `get_count()` helper on the rate limiter, frontend API client functions, and a `DocumentList` component integrated into the `ChatShell` sidebar. ~4 new files, 8 updates, ~20 new tests.

## User Story

> As a user with uploaded manuals, I want to see my documents, my quota usage, and delete documents I no longer need, so that I can manage my workspace within limits and stay informed about my remaining capacity.

## Metadata

| Field | Value |
|-------|-------|
| Type | NEW_CAPABILITY |
| Complexity | MEDIUM |
| Systems Affected | Backend (new router, new service, rate limiter update, main.py); Frontend (new component, api-client update, ChatShell update, page update) |
| Jira Issue | STORY-21 |

---

## Patterns to Follow

### Thin router, fat service
```python
# SOURCE: backend/app/routers/upload.py:21-58
@router.post("")
async def upload_pdf(file: UploadFile = File(...), current_user: User = Depends(get_current_user), session: AsyncSession = Depends(get_session)):
    ...
    try:
        accepted = await upload_service.accept_upload(...)
    except UploadServiceError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message) from e
    return {...}
```

### Error class with `status_code` → `HTTPException`
```python
# SOURCE: backend/app/services/upload_service.py:17-27
class UploadServiceError(Exception):
    def __init__(self, message: str, status_code: int, ...) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
```

### Singleton service with module-level instance
```python
# SOURCE: backend/app/services/upload_service.py:138-139
class UploadService:
    ...
upload_service = UploadService()
```

### MinIO cleanup by prefix (existing, unused until now)
```python
# SOURCE: backend/app/services/minio_service.py:58-65
def delete_objects_by_prefix(self, bucket: str, prefix: str) -> int:
    client = self._ensure_connected()
    count = 0
    objects = client.list_objects(bucket_name=bucket, prefix=prefix, recursive=True)
    for obj in objects:
        client.remove_object(bucket_name=bucket, object_name=obj.object_name)
        count += 1
    return count
```

### Qdrant filter-based delete (pattern from conftest teardown)
```python
# SOURCE: backend/tests/conftest.py:416-428
await client.delete(
    collection_name="manual_chunks",
    points_selector=qmodels.Filter(must=[
        qmodels.FieldCondition(key="doc_id", match=qmodels.MatchValue(value=str(doc_id)))
    ]),
    wait=True,
)
```

### Redis async delete
```python
# SOURCE: backend/app/services/redis_client.py:55-58
async def delete(self, key: str) -> bool:
    client = self._ensure_connected()
    result = await client.delete(key)
    return bool(result)
```

### Rate limiter pattern (for extending with `get_count`)
```python
# SOURCE: backend/app/services/rate_limiter.py:15-42
class RateLimiter:
    async def check_and_increment(self, user_id, limit, ttl=3600, key_prefix="upload_count") -> RateLimitResult:
        key = f"{key_prefix}:{user_id}"
        count = await redis_client.increment_with_ttl(key, ttl)
        ...
```

### Frontend API client pattern (fetch + error handling)
```typescript
// SOURCE: frontend/lib/api-client.ts:64-78
export async function uploadPdf(file: File): Promise<UploadResponse> {
  const token = getClientSessionToken();
  const response = await fetch(`${getBackendBaseUrl()}/upload`, {
    method: "POST",
    headers: token ? { Authorization: `Bearer ${token}` } : undefined,
    body: formData,
  });
  const data = await response.json();
  if (!response.ok) throw new UploadError(response.status, data.detail || "Upload failed");
  return data as UploadResponse;
}
```

### Client component pattern
```tsx
// SOURCE: frontend/components/Header.tsx:1-4
"use client";
import { signOut, useSession } from "next-auth/react";
export function Header() { ... }
```

### ChatShell children slot (CopilotKit v2 render-function)
```tsx
// SOURCE: frontend/components/ChatShell.tsx:19-25
<CopilotSidebar ...>
  {() => (
    <>
      <UploadPanel />
      <ImageRenderer />
    </>
  )}
</CopilotSidebar>
```

### ChatEnabledContext consumer pattern
```tsx
// SOURCE: frontend/components/ChatShell.tsx:6,9
import { useChatEnabled } from "./ChatEnabledContext";
const { chatEnabled } = useChatEnabled();
```

### Router registration in main.py
```python
# SOURCE: backend/app/main.py:43-45
app.include_router(health.router)
app.include_router(upload.router)
app.include_router(chat.router)
```

### Async DB query pattern (service layer)
```python
# SOURCE: backend/app/services/upload_status_service.py:119-125
result = await session.execute(
    select(Document).where(Document.user_id == user_id)
    .order_by(Document.created_at.desc()).limit(1)
)
doc = result.scalar_one_or_none()
```

### Test: router with dependency override + httpx.AsyncClient
```python
# SOURCE: backend/tests/test_upload_router.py (pattern)
def _create_test_app(db_session):
    app = FastAPI()
    async def _mock_session(): yield db_session
    app.dependency_overrides[get_session] = _mock_session
    app.include_router(upload.router)
    return app

transport = ASGITransport(app=app)
async with AsyncClient(transport=transport, base_url="http://test") as client:
    response = await client.get("/documents", headers={"Authorization": f"Bearer {token}"})
```

### Test: MinIO mock fixture
```python
# SOURCE: backend/tests/conftest.py:192-200
@pytest_asyncio.fixture
async def minio_service():
    from app.services.minio_service import minio_service as _svc
    mock = MagicMock()
    _svc._client = mock
    _svc._ready = True
    yield _svc, mock
    _svc._ready = False
    _svc._client = None
```

### Test: Qdrant in-memory fixture
```python
# SOURCE: backend/tests/conftest.py:134-152
@pytest_asyncio.fixture
async def qdrant_client():
    qd = AsyncQdrantClient(":memory:")
    wrapper = QdrantClientWrapper()
    wrapper._client = qd
    wrapper._ready = True
    await wrapper.setup_collection()
    yield wrapper
    wrapper._ready = False
    await qd.close()
```

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `backend/app/services/document_service.py` | CREATE | `DocumentService` (singleton) with `list_documents()`, `delete_document()`, `delete_all_user_data()`. Orchestrates Qdrant + MinIO + PostgreSQL cleanup. |
| `backend/app/routers/documents.py` | CREATE | `GET /documents`, `DELETE /documents/{doc_id}`, `POST /cleanup/all` endpoints. |
| `backend/app/main.py` | UPDATE | Register `documents.router`. |
| `backend/app/services/rate_limiter.py` | UPDATE | Add `get_count(user_id)` method to read current upload count without incrementing. |
| `backend/tests/test_document_service.py` | CREATE | Service unit tests for list/delete/cleanup. |
| `backend/tests/test_documents_router.py` | CREATE | Router tests for all 3 endpoints. |
| `frontend/lib/api-client.ts` | UPDATE | Add `Document`, `DocumentsResponse` types; `fetchDocuments()`, `deleteDocument()`, `cleanupAll()` functions. |
| `frontend/components/DocumentList.tsx` | CREATE | Document list with delete buttons, quota display, rate-limit indicator. |
| `frontend/components/ChatShell.tsx` | UPDATE | Mount `<DocumentList />` in the sidebar alongside `<UploadPanel />`. |
| `frontend/app/page.tsx` | UPDATE | Fetch documents server-side, pass to `DocumentList` as initial data. |

**Totals**: 4 new files, 6 updated files, ~20 new tests, 0 new deps, 0 new env vars.

---

## Tasks

### Task 1: Add `get_count()` to `RateLimiter`

- **File**: `backend/app/services/rate_limiter.py`
- **Action**: UPDATE
- **Implement**: Add a new method to `RateLimiter`:
  ```python
  async def get_count(self, user_id: uuid.UUID, key_prefix: str = "upload_count") -> int:
      key = f"{key_prefix}:{user_id}"
      value = await redis_client.get(key)
      return int(value) if value else 0
  ```
  This reads the current upload count from Redis without incrementing it. Uses the existing `redis_client.get()` at `redis_client.py:45-48`.
- **Mirror**: `backend/app/services/rate_limiter.py:16-24` (existing method signature pattern with `key_prefix`).
- **Validate**: `cd backend && pytest tests/test_rate_limiter.py -v`

### Task 2: Create `DocumentService` with list, delete, and cleanup-all

- **File**: `backend/app/services/document_service.py`
- **Action**: CREATE
- **Implement**:
  - `class DocumentServiceError(Exception)` with `message: str` and `status_code: int` (mirror `UploadServiceError` at `upload_service.py:17-27`).
  - `class DocumentItem(BaseModel)`: `id: uuid.UUID, filename: str, page_count: int, status: str, image_count: int, created_at: datetime`.
  - `class DocumentListResult(BaseModel)`: `documents: list[DocumentItem], quota_used: int, quota_max: int, uploads_this_hour: int, uploads_max: int`.
  - `class DocumentService`:
    - `async def list_documents(self, *, user_id: uuid.UUID, session: AsyncSession) -> DocumentListResult`:
      1. Query all documents for user: `select(Document).where(Document.user_id == user_id).order_by(Document.created_at.desc())`.
      2. For each doc, count images: `select(func.count()).select_from(Image).where(Image.doc_id == doc.id)`.
      3. Get quota: `select(func.count()).select_from(Document).where(Document.user_id == user_id)`.
      4. Get rate limit count: `await rate_limiter.get_count(user_id)`.
      5. Return `DocumentListResult` with `quota_max=settings.max_documents_per_user`, `uploads_max=settings.max_uploads_per_hour`.
    - `async def delete_document(self, *, document_id: uuid.UUID, user_id: uuid.UUID, session: AsyncSession) -> None`:
      1. `doc = await session.get(Document, document_id)`. If None: raise `DocumentServiceError("Document not found", 404)`.
      2. If `doc.user_id != user_id`: raise `DocumentServiceError("Not authorized", 403)`.
      3. Delete Qdrant points: `await qdrant_client.get_client().delete(collection_name=settings.qdrant_collection, points_selector=qmodels.FilterSelector(filter=qmodels.Filter(must=[qmodels.FieldCondition(key="doc_id", match=qmodels.MatchValue(value=str(document_id)))])))`.
      4. Delete MinIO images: `await asyncio.to_thread(minio_service.delete_objects_by_prefix, settings.minio_bucket_images, f"images/{user_id}/{document_id}/")`.
      5. Delete MinIO temp: `await asyncio.to_thread(minio_service.delete_objects_by_prefix, settings.minio_bucket_temp, f"temp/{user_id}/{document_id}/")`.
      6. Delete DB: `await session.delete(doc)` (cascades to Image rows via FK). `await session.commit()`.
      7. Check remaining docs: `select(func.count()).select_from(Document).where(Document.user_id == user_id)`. If 0: `await redis_client.delete(f"chat_enabled:{user_id}")`.
    - `async def delete_all_user_data(self, *, user_id: uuid.UUID, session: AsyncSession) -> None`:
      1. Query all user docs: `select(Document).where(Document.user_id == user_id)`.
      2. For each doc: delete Qdrant points by doc_id, delete MinIO images prefix, delete MinIO temp prefix.
      3. Delete all DB docs (cascades to images): `delete(Document).where(Document.user_id == user_id)`.
      4. Delete chat messages: `delete(ChatMessage).where(ChatMessage.user_id == user_id)`.
      5. `await session.commit()`.
      6. Clear Redis: `await redis_client.delete(f"chat_enabled:{user_id}")`.
  - Module singleton: `document_service = DocumentService()`.
- **Mirror**: `backend/app/services/upload_service.py:37-139` (class structure); `backend/app/services/upload_status_service.py:45-142` (DB query + error pattern).
- **Validate**: `cd backend && python -c "from app.services.document_service import document_service; print('OK')"`

### Task 3: Create `documents` router

- **File**: `backend/app/routers/documents.py`
- **Action**: CREATE
- **Implement**:
  - `router = APIRouter(tags=["documents"])`
  - `@router.get("/documents", response_model=DocumentListResult)`:
    - Deps: `current_user: User = Depends(get_current_user)`, `session: AsyncSession = Depends(get_session)`.
    - Try: `return await document_service.list_documents(user_id=current_user.id, session=session)`.
    - Except `DocumentServiceError` → `HTTPException`.
  - `@router.delete("/documents/{doc_id}")`:
    - Deps: `doc_id: uuid.UUID` path param, `current_user`, `session`.
    - Try: `await document_service.delete_document(document_id=doc_id, user_id=current_user.id, session=session)`.
    - Return `Response(status_code=204)`.
    - Except `DocumentServiceError` → `HTTPException`.
  - `@router.post("/cleanup/all")`:
    - Deps: `current_user`, `session`.
    - Try: `await document_service.delete_all_user_data(user_id=current_user.id, session=session)`.
    - Return `Response(status_code=204)`.
    - Except `DocumentServiceError` → `HTTPException`.
- **Mirror**: `backend/app/routers/upload.py:21-58` (router structure + error mapping).
- **Validate**: `cd backend && python -c "from app.routers.documents import router; print([r.path for r in router.routes])"`

### Task 4: Register `documents` router in `main.py`

- **File**: `backend/app/main.py`
- **Action**: UPDATE
- **Implement**: Add `from app.routers import documents` to imports, and `app.include_router(documents.router)` after the existing router registrations.
- **Mirror**: `backend/app/main.py:8,43-45` (existing router imports + registration).
- **Validate**: `cd backend && python -c "from app.main import app; paths = [r.path for r in app.routes]; assert '/documents' in paths; print('OK')"`

### Task 5: Backend tests for `DocumentService`

- **File**: `backend/tests/test_document_service.py`
- **Action**: CREATE
- **Implement** (uses `db_session`, `qdrant_client`, `minio_service` fixtures from conftest):
  - `class TestListDocuments`:
    - `test_empty_list_returns_zero_quota`: No docs → `documents=[]`, `quota_used=0`, `quota_max=3`.
    - `test_lists_user_documents_with_image_count`: Seed 2 docs with images → returns 2 items with correct `image_count`.
    - `test_excludes_other_user_documents`: Two users, only current user's docs returned.
    - `test_quota_used_reflects_document_count`: 2 docs → `quota_used=2`.
  - `class TestDeleteDocument`:
    - `test_deletes_document_and_images_from_db`: Create doc + image rows, delete, verify gone from DB.
    - `test_returns_404_for_nonexistent_document`: Random UUID → raises 404.
    - `test_returns_403_for_other_users_document`: Other user's doc → raises 403.
    - `test_deletes_qdrant_points`: Seed Qdrant points, delete doc, verify points removed.
    - `test_deletes_minio_objects`: Mock MinIO, verify `delete_objects_by_prefix` called with correct paths.
    - `test_clears_chat_enabled_when_last_document_deleted`: Seed 1 doc, delete, verify `redis_client.delete` called for `chat_enabled:{user_id}`.
    - `test_preserves_chat_enabled_when_documents_remain`: Seed 2 docs, delete 1, verify `redis_client.delete` NOT called.
  - `class TestDeleteAllUserData`:
    - `test_deletes_all_documents`: Seed 3 docs, cleanup-all, verify 0 docs remain.
    - `test_deletes_chat_messages`: Seed chat messages, cleanup-all, verify 0 messages remain.
    - `test_clears_chat_enabled`: Verify `redis_client.delete` called.
    - `test_cleans_minio_for_all_documents`: Verify `delete_objects_by_prefix` called for each doc.
    - `test_cleans_qdrant_for_all_documents`: Verify Qdrant delete for each doc.
- **Validate**: `cd backend && pytest tests/test_document_service.py -v`

### Task 6: Backend router tests for documents endpoints

- **File**: `backend/tests/test_documents_router.py`
- **Action**: CREATE
- **Implement** (uses `_create_test_app` factory, `httpx.AsyncClient` + `ASGITransport`):
  - `class TestGetDocuments`:
    - `test_200_returns_documents_list`: Seed docs → 200 with `documents` array.
    - `test_200_empty_list`: No docs → 200 with empty `documents` and `quota_used=0`.
    - `test_401_without_token`: No auth header → 401/422.
    - `test_401_with_invalid_token`: Bad JWT → 401.
  - `class TestDeleteDocument`:
    - `test_204_deletes_document`: Create doc, delete → 204, verify gone from DB.
    - `test_404_nonexistent`: Random UUID → 404.
    - `test_403_other_users_document`: Other user's doc → 403.
    - `test_401_without_token`: No auth → 401/422.
  - `class TestCleanupAll`:
    - `test_204_deletes_all_user_data`: Seed docs → 204, verify all gone.
    - `test_401_without_token`: No auth → 401/422.
    - `test_only_affects_current_user`: Two users, cleanup one, other's data intact.
- **Validate**: `cd backend && pytest tests/test_documents_router.py -v`

### Task 7: Frontend API client additions

- **File**: `frontend/lib/api-client.ts`
- **Action**: UPDATE
- **Implement**: Add types and functions after existing code:
  ```typescript
  export interface DocumentItem {
    id: string;
    filename: string;
    page_count: number;
    status: string;
    image_count: number;
    created_at: string;
  }

  export interface DocumentsResponse {
    documents: DocumentItem[];
    quota_used: number;
    quota_max: number;
    uploads_this_hour: number;
    uploads_max: number;
  }

  export async function fetchDocuments(): Promise<DocumentsResponse> {
    const token = getClientSessionToken();
    const response = await fetch(`${getBackendBaseUrl()}/documents`, {
      headers: token ? { Authorization: `Bearer ${token}` } : undefined,
    });
    const data = await response.json();
    if (!response.ok) throw new UploadError(response.status, data.detail || "Failed to fetch documents");
    return data as DocumentsResponse;
  }

  export async function deleteDocument(docId: string): Promise<void> {
    const token = getClientSessionToken();
    const response = await fetch(`${getBackendBaseUrl()}/documents/${docId}`, {
      method: "DELETE",
      headers: token ? { Authorization: `Bearer ${token}` } : undefined,
    });
    if (!response.ok) {
      const data = await response.json();
      throw new UploadError(response.status, data.detail || "Failed to delete document");
    }
  }

  export async function cleanupAll(): Promise<void> {
    const token = getClientSessionToken();
    const response = await fetch(`${getBackendBaseUrl()}/cleanup/all`, {
      method: "POST",
      headers: token ? { Authorization: `Bearer ${token}` } : undefined,
    });
    if (!response.ok) {
      const data = await response.json();
      throw new UploadError(response.status, data.detail || "Failed to delete all data");
    }
  }
  ```
- **Mirror**: `frontend/lib/api-client.ts:64-90` (existing `uploadPdf` + `getUploadStatus` pattern).
- **Validate**: `cd frontend && npx tsc --noEmit`

### Task 8: Frontend `DocumentList` component

- **File**: `frontend/components/DocumentList.tsx`
- **Action**: CREATE
- **Implement**: `"use client"` component. Structure:
  - Props: `{ initialDocuments: DocumentItem[]; quotaUsed: number; quotaMax: number; uploadsThisHour: number; uploadsMax: number }`.
  - State: `documents`, `quotaUsed`, `uploadsThisHour`, `deletingId`, `confirmDeleteId`, `error`.
  - Fetches documents on mount via `useEffect` → `fetchDocuments()`, updates state.
  - Renders:
    - Quota indicator: `"X of Y documents used"` with visual bar.
    - Rate limit indicator: `"Z uploads remaining this hour"`.
    - Document list: each item shows filename, page count, status badge, image count, delete button.
    - Delete flow: click delete → show confirmation inline ("Are you sure?") → confirm calls `deleteDocument(id)` → refresh list → if last doc deleted, call `setChatEnabled(false)` from `useChatEnabled`.
    - Error display for failed operations.
  - Status badges: `completed` (green), `parsing`/`captioning`/`embedding` (blue/processing), `queued` (gray), `failed` (red).
  - Tailwind styling: `rounded-lg border`, `text-sm`, consistent with `UploadPanel` palette (gray-300, blue-500, red-600, green-600).
- **Mirror**: `frontend/components/UploadPanel.tsx:1-139` (client component, state management, error handling); `frontend/components/Header.tsx:10-23` (Tailwind layout pattern).
- **Validate**: `cd frontend && npx tsc --noEmit`

### Task 9: Integrate `DocumentList` into `ChatShell`

- **File**: `frontend/components/ChatShell.tsx`
- **Action**: UPDATE
- **Implement**:
  - Import `DocumentList` component.
  - Pass-through: The `DocumentList` will fetch its own data on mount (client-side). No props needed from `ChatShell`.
  - Mount `<DocumentList />` before `<UploadPanel />` in the CopilotSidebar children slot:
    ```tsx
    {() => (
      <>
        <DocumentList />
        <UploadPanel />
        <ImageRenderer />
      </>
    )}
    ```
- **Mirror**: `frontend/components/ChatShell.tsx:19-25` (existing children slot).
- **Validate**: `cd frontend && npx tsc --noEmit && npm run build`

### Task 10: Backend `rate_limiter` tests for `get_count`

- **File**: `backend/tests/test_rate_limiter.py`
- **Action**: UPDATE (additive)
- **Implement**: Add `class TestGetCount`:
  - `test_returns_zero_when_no_key`: No Redis key → returns 0.
  - `test_returns_current_count`: Set key via `increment_with_ttl`, then `get_count` returns same value.
  - `test_does_not_increment`: Call `get_count` twice, value unchanged.
- **Validate**: `cd backend && pytest tests/test_rate_limiter.py -v`

### Task 11: End-to-end validation

- **Action**: Validation
- **Implement**:
  1. `cd backend && pytest -v` — all existing + new tests pass.
  2. `cd frontend && npx tsc --noEmit && npm run build` — TypeScript + production build.
  3. Verify router registration: `python -c "from app.main import app; print(sorted([r.path for r in app.routes if 'doc' in r.path or 'cleanup' in r.path]))"` shows `/cleanup/all`, `/documents`, `/documents/{doc_id}`.
- **Validate**: All checks pass.

---

## Risks & Mitigations

| Risk | Mitigation |
|------|-----------|
| Qdrant delete by `doc_id` filter could be slow with many points | `doc_id` is indexed (keyword); delete is async and non-blocking for the user |
| MinIO `delete_objects_by_prefix` iterates objects one-by-one | Acceptable for 10-page docs (max ~50 images); not a bottleneck |
| `DELETE /documents/{doc_id}` races with in-progress Celery task | Document status check: if status is `queued`/`parsing`/`captioning`/`embedding`, return 409 Conflict with message "Document is still processing" |
| Chat messages orphaned after document deletion | Chat messages are user-scoped, not doc-scoped; they persist across document lifecycle (by design) |
| `chat_enabled` flag cleared prematurely if user has other completed docs | Only clear `chat_enabled` when remaining doc count reaches 0 |
| Frontend `DocumentList` fetches on mount — extra API call | Cheap indexed query; acceptable for MVP. Can add SWR/caching later |

---

## Validation

```bash
# Backend
cd backend
pytest -v
python -c "from app.main import app; paths = [r.path for r in app.routes]; assert '/documents' in paths; assert '/cleanup/all' in paths; print('OK')"

# Frontend
cd frontend
npx tsc --noEmit
npm run build
```

---

## Acceptance Criteria

- [ ] `GET /documents` returns 200 with `{ documents: [...], quota_used, quota_max, uploads_this_hour, uploads_max }`
- [ ] `GET /documents` returns 401 without valid JWT
- [ ] `DELETE /documents/{doc_id}` returns 204 and removes document, Qdrant points, MinIO objects, and DB rows
- [ ] `DELETE /documents/{doc_id}` returns 404 for nonexistent document
- [ ] `DELETE /documents/{doc_id}` returns 403 for other user's document
- [ ] `DELETE /documents/{doc_id}` returns 409 if document is still processing
- [ ] `DELETE /documents/{doc_id}` clears `chat_enabled` Redis flag when last document deleted
- [ ] `POST /cleanup/all` returns 204 and removes all user documents, images, Qdrant points, MinIO objects, chat messages
- [ ] `POST /cleanup/all` clears `chat_enabled` Redis flag
- [ ] `POST /cleanup/all` only affects the authenticated user's data
- [ ] Frontend shows "X of 3 documents used" quota indicator
- [ ] Frontend shows "Y uploads remaining this hour" rate limit indicator
- [ ] Frontend document list shows filename, page count, status, image count
- [ ] Delete button shows confirmation before executing
- [ ] Deleting last document locks chat interface
- [ ] All existing backend tests pass
- [ ] ~20 new tests added (service + router + rate_limiter)
- [ ] `npx tsc --noEmit` passes
- [ ] `npm run build` succeeds
- [ ] No new top-level dependencies
- [ ] No code comments in new/modified files
