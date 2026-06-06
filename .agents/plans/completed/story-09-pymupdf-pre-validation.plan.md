# Plan: Implement Upload Pre-Validation with PyMuPDF

## Summary

Create a `PdfValidator` service that uses PyMuPDF (`fitz`) to inspect uploaded PDFs for page count and image presence, plus a `POST /upload` router endpoint that authenticates the user, validates file size, runs the PDF validation, and returns structured 400/413 errors matching the PRD API spec. STORY-09 is backend-only and scoped to validation — quota checks, rate limiting, MinIO temp save, and Celery enqueue are owned by STORY-10 and STORY-11. On success, the endpoint returns a generated `task_id` UUID (a forward-compatible stub; STORY-10 will wire it to the Celery queue).

## User Story

As a user
I want my PDF upload to be validated before expensive processing starts
So that I get immediate feedback if the file is too large, too long, or lacks images

## Metadata

| Field | Value |
|-------|-------|
| Type | NEW_CAPABILITY |
| Complexity | MEDIUM |
| Systems Affected | Backend upload service, Backend router, Backend tests |
| Jira Issue | STORY-09 |

---

## Patterns to Follow

### Stateless service singleton
```python
# SOURCE: backend/app/services/auth.py:7-28
class AuthService:
    async def find_or_create_user(...) -> User: ...

auth_service = AuthService()
```
Module-level singleton, simple methods, no `_client`/`_ready` state when stateless.

### HTTP error pattern
```python
# SOURCE: backend/app/dependencies.py:15-23
if not authorization.startswith("Bearer "):
    raise HTTPException(status_code=401, detail="Invalid or expired authentication token")
```
Raise `HTTPException` with `status_code` + `detail`. Returns `{"detail": "..."}` automatically.

### Auth dependency injection
```python
# SOURCE: backend/app/dependencies.py:11-14
async def get_current_user(
    authorization: str = Header(...),
    session: AsyncSession = Depends(get_session),
) -> User:
```
Inject `Depends(get_current_user)` to get authenticated `User`; raises 401/422 automatically.

### Settings — quotas already exist
```python
# SOURCE: backend/app/config.py:25-28
max_documents_per_user: int = 3
max_pages_per_document: int = 10
max_file_size_mb: int = 100
max_uploads_per_hour: int = 5
```
All three quota/limit settings already exist — no new config fields needed.

### Test: FastAPI app + dependency_overrides + httpx.ASGITransport
```python
# SOURCE: backend/tests/test_auth.py:57-69
def _create_test_app(db_session: AsyncSession) -> FastAPI:
    app = FastAPI()
    async def _mock_session():
        yield db_session
    app.dependency_overrides[get_session] = _mock_session
    @app.get("/test-auth")
    async def _test(user: User = Depends(get_current_user)):
        return {"github_id": user.github_id, "email": user.email}
    return app
```
Build a minimal FastAPI app per test, override `get_session`, drive requests via `httpx.ASGITransport`.

### Test: external SDK via unittest.mock.patch
```python
# SOURCE: backend/tests/test_minio_service.py:11-27
@patch("app.services.minio_service.Minio")
def test_connect_initializes_client_and_buckets(self, MockMinio):
    mock_client = MagicMock()
    mock_client.bucket_exists.return_value = True
    MockMinio.return_value = mock_client
    service = MinIOService()
    service.connect()
```
Use `unittest.mock.patch` to substitute third-party SDK constructors.

### Lifespan init ordering (no change required)
```python
# SOURCE: backend/app/main.py:11-21
@asynccontextmanager
async def lifespan(app: FastAPI):
    await qdrant_client.connect()
    await redis_client.connect()
    minio_service.connect()
    try:
        yield
    finally:
        minio_service.disconnect()
        await redis_client.disconnect()
        await qdrant_client.disconnect()
```
Connect in order, disconnect in reverse. `PdfValidator` is stateless, so no lifespan wiring needed.

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------||
| `backend/app/services/pdf_validator.py` | CREATE | `PdfValidator` class + `PdfValidationError` exception + `PdfValidationResult` value type + module singleton |
| `backend/app/routers/__init__.py` | CREATE | Empty package marker for routers |
| `backend/app/routers/upload.py` | CREATE | `POST /upload` endpoint that authenticates, validates size + PDF, returns task_id |
| `backend/app/main.py` | UPDATE | Import `app.routers.upload` and call `app.include_router(upload.router)` |
| `backend/tests/test_pdf_validator.py` | CREATE | Unit tests using real minimal PDFs (in-memory) covering each validation branch |
| `backend/tests/test_upload_router.py` | CREATE | Endpoint tests with FastAPI test app, `dependency_overrides`, and mocked validator |

---

## Tasks

Execute in order. Each task is atomic and verifiable.

### Task 1: Create `PdfValidator` service
- **File**: `backend/app/services/pdf_validator.py`
- **Action**: CREATE
- **Implement**:
  - `class PdfValidationError(Exception)` with attributes `message: str` and `status_code: int`. Set both in `__init__`.
  - `class PdfValidationResult` (Pydantic `BaseModel` to match FastAPI body conventions) with `page_count: int` and `image_count: int`.
  - `class PdfValidator`:
    - `validate_size(size_bytes: int) -> None`: raises `PdfValidationError(message=f"File too large. Max size is {settings.max_file_size_mb}MB.", status_code=413)` when `size_bytes > settings.max_file_size_mb * 1024 * 1024`.
    - `validate(data: bytes) -> PdfValidationResult`:
      - Wrap `fitz.open(stream=data, filetype="pdf")` in `try/finally`; in `finally` close the doc if opened.
      - On open exception → raise `PdfValidationError("Invalid PDF file.", status_code=400)`.
      - `page_count = len(doc)`; if `> settings.max_pages_per_document` → raise `PdfValidationError(f"Document has {page_count} pages. Max allowed is {settings.max_pages_per_document} pages.", status_code=400)`.
      - `image_count = sum(len(p.get_images()) for p in doc)` (raster only); if `== 0` → raise `PdfValidationError("PDF does not contain any images. This app is designed for visual manuals.", status_code=400)`.
      - Return `PdfValidationResult(page_count=page_count, image_count=image_count)`.
  - Module-level singleton: `pdf_validator = PdfValidator()`.
- **Mirror**: `backend/app/services/auth.py:7-28` — stateless service class with module singleton
- **Validate**: `cd backend && python -c "from app.services.pdf_validator import pdf_validator; print('OK')"`

### Task 2: Create routers package marker
- **File**: `backend/app/routers/__init__.py`
- **Action**: CREATE (empty file)
- **Validate**: `ls backend/app/routers/`

### Task 3: Create upload router
- **File**: `backend/app/routers/upload.py`
- **Action**: CREATE
- **Implement**:
  - Imports: `uuid`, `fastapi.{APIRouter, Depends, File, HTTPException, UploadFile}`, `app.dependencies.get_current_user`, `app.db.models.User`, `app.services.pdf_validator.{PdfValidationError, pdf_validator}`.
  - `router = APIRouter(prefix="/upload", tags=["upload"])`.
  - `POST ""` handler `upload_pdf(file: UploadFile = File(...), current_user: User = Depends(get_current_user))`:
    - `data = await file.read()`.
    - `pdf_validator.validate_size(len(data))`.
    - Wrap `pdf_validator.validate(data)` in `try/except PdfValidationError` → raise `HTTPException(status_code=e.status_code, detail=e.message)`.
    - Return JSON: `{"task_id": str(uuid.uuid4()), "status": "queued", "message": "Document accepted for processing.", "page_count": result.page_count, "image_count": result.image_count}` with `status_code=200`.
- **Mirror**: `backend/app/dependencies.py:11-37` for auth dep usage and `HTTPException` construction
- **Validate**: `cd backend && python -c "from app.routers.upload import router; print('OK')"`

### Task 4: Register upload router in FastAPI app
- **File**: `backend/app/main.py`
- **Action**: UPDATE
- **Implement**: Add `from app.routers import upload` to imports. After the `app = FastAPI(...)` block, add `app.include_router(upload.router)`.
- **Validate**: `cd backend && python -c "from app.main import app; print([r.path for r in app.routes if 'upload' in r])"` should list `/upload`.

### Task 5: Create `PdfValidator` unit tests
- **File**: `backend/tests/test_pdf_validator.py`
- **Action**: CREATE
- **Implement** (generate real in-memory PDFs via `fitz` + `new_page()` + `insert_image()` + `tobytes()`):
  - `TestValidateSize`:
    - `test_raises_413_when_oversize`: pass `size = settings.max_file_size_mb * 1024 * 1024 + 1`; expect `PdfValidationError` with `status_code == 413` and message containing `"Max size"`.
    - `test_accepts_exact_limit_size`: pass `size = settings.max_file_size_mb * 1024 * 1024`; expect no error.
  - `TestValidate`:
    - `test_returns_page_count_and_image_count_for_valid_pdf`: build PDF with 3 pages, each with 1 image (1×1 PNG bytes); expect `page_count == 3, image_count == 3`.
    - `test_raises_400_for_too_many_pages`: build PDF with `settings.max_pages_per_document + 1` pages (no images needed since page check runs first); expect `status_code == 400` and message contains `"Max allowed"`.
    - `test_raises_400_for_no_images`: build PDF with 2 pages, 0 images; expect `status_code == 400` and message contains `"does not contain any images"`.
    - `test_raises_400_for_invalid_pdf_bytes`: pass `b"not a pdf"`; expect `status_code == 400` and message contains `"Invalid PDF file"`.
    - `test_raises_400_for_truncated_pdf`: build a valid PDF, truncate bytes; expect `status_code == 400`.
- **Mirror**: `backend/tests/test_minio_service.py:1-27` for class organization; `pytest.ini` already sets `asyncio_mode = auto` (tests can be sync since `fitz` is sync)
- **Validate**: `cd backend && pytest tests/test_pdf_validator.py -v`

### Task 6: Create upload router tests
- **File**: `backend/tests/test_upload_router.py`
- **Action**: CREATE
- **Implement**: Per-test FastAPI app pattern from `test_auth.py:57-69`. Override `get_session` with the `db_session` fixture. Use `make_test_token` for JWT. Mock `app.routers.upload.pdf_validator` via `monkeypatch.setattr` (or `unittest.mock.patch` decorator). Use `httpx.ASGITransport`. Test classes:
  - `TestUploadAuth`:
    - `test_missing_header_raises_401_or_422`: no Authorization header.
    - `test_invalid_token_raises_401`: invalid Bearer.
  - `TestUploadSize`:
    - `test_413_when_file_exceeds_size_limit`: monkeypatch `validate_size` to raise `PdfValidationError("File too large. Max size is 100MB.", 413)`; expect 413.
  - `TestUploadPdf`:
    - `test_400_when_too_many_pages`: monkeypatch `validate` to raise `PdfValidationError("Document has 24 pages. Max allowed is 10 pages.", 400)`; expect 400.
    - `test_400_when_no_images`: monkeypatch `validate` to raise `PdfValidationError("PDF does not contain any images. This app is designed for visual manuals.", 400)`; expect 400.
    - `test_400_when_invalid_pdf`: monkeypatch `validate` to raise `PdfValidationError("Invalid PDF file.", 400)`; expect 400.
  - `TestUploadSuccess`:
    - `test_returns_task_id_and_status_on_valid_upload`: monkeypatch `validate_size` to no-op and `validate` to return `PdfValidationResult(page_count=5, image_count=8)`. POST a small dummy file with valid Bearer. Expect 200, valid UUID4 in `task_id`, `status == "queued"`, `page_count == 5`, `image_count == 8`, `message` non-empty.
- **Mirror**: `backend/tests/test_auth.py:57-178`
- **Validate**: `cd backend && pytest tests/test_upload_router.py -v`

### Task 7: Verify end-to-end
- **Action**: N/A (validation only)
- **Implement**: Run the full test suite, confirm zero regressions; verify the route is registered on the app.
- **Validate**:
  ```bash
  cd backend && pytest -v
  cd backend && python -c "from app.main import app; print(sorted(r.path for r in app.routes))"
  ```

---

## Validation

```bash
# Type check / import smoke
cd backend && python -c "from app.services.pdf_validator import pdf_validator; from app.routers.upload import router; print('OK')"

# Router registered
cd backend && python -c "from app.main import app; print([r.path for r in app.routes if 'upload' in r])"

# Full test suite
cd backend && pytest -v
```

---

## Acceptance Criteria

- [ ] `PdfValidator.validate_size()` raises `PdfValidationError(status_code=413)` when `size > max_file_size_mb * 1024 * 1024`
- [ ] `PdfValidator.validate()` raises `PdfValidationError(status_code=400)` when page count exceeds `max_pages_per_document`
- [ ] `PdfValidator.validate()` raises `PdfValidationError(status_code=400)` when no raster images are detected across all pages
- [ ] `PdfValidator.validate()` raises `PdfValidationError(status_code=400)` on malformed/truncated PDF bytes
- [ ] `POST /upload` returns 401/422 without a valid Bearer token
- [ ] `POST /upload` returns 413 with the PRD-spec message when file exceeds size limit
- [ ] `POST /upload` returns 400 with the PRD-spec message for page count / no images / invalid PDF
- [ ] `POST /upload` returns 200 with `task_id` (UUID4), `status: "queued"`, `page_count`, `image_count`, and `message` on success
- [ ] Router registered on `app.main`; visible in `app.routes`
- [ ] All tests pass; zero regressions in existing 33 tests
- [ ] No code comments in any new/modified file
- [ ] Follows existing service patterns (singleton, module-level instance)

---

## Key Design Decisions

1. **Sync `PdfValidator`** — `fitz` is sync; matches `minio_service` style. Validator is called directly from the async endpoint; PyMuPDF on <100MB is fast (<1s typical). No need for `asyncio.to_thread`.
2. **`PdfValidationError` carries `status_code`** — Validator stays HTTP-agnostic; router maps to `HTTPException` cleanly with a single try/except.
3. **Read body in one go** — `file.size` may be `None` for chunked uploads; reading the body and checking `len(data)` is the safest single check. 100MB ceiling keeps memory bounded on the MVP VPS.
4. **Stub `task_id` (UUID4)** — STORY-09 owns validation only. STORY-10 (quota/rate-limit) and STORY-11 (Celery) will wire this UUID to a real task. Stable contract for downstream stories and frontend tests.
5. **No new config fields** — `max_pages_per_document`, `max_file_size_mb` already exist in `config.py:26-27`.
6. **Real PDFs in tests, not mocks of `fitz`** — Generating minimal PDFs in-memory exercises the real parser and catches regressions. Mocks would hide real-world parser behavior on malformed inputs.
7. **Raster images only (`page.get_images()`)** — Matches the image-captioning pipeline (STORY-13 calls a vision LLM on raster). Vector drawings are not captionable downstream.

---

## Risks

| Risk | Mitigation |
|------|------------|
| 100MB PDF in FastAPI worker memory | Bounded by `max_file_size_mb`; acceptable for MVP VPS (6 vCPU / 12GB). |
| PyMuPDF CVEs on malformed PDFs | `pymupdf>=1.24.0` pinned in `requirements.txt:22`; actively maintained. |
| `file.size == None` on chunked uploads | Read body once with `await file.read()`; check `len(data)`. |
| `file.read()` consumes the body before validation | Acceptable — endpoint does not forward the body to another consumer in STORY-09. STORY-10 will save `data` to MinIO directly. |
| Test PDF generation slow | Use `fitz.new_page()` + tiny PNG bytes; < 1s for 10 test PDFs. |

---

## Out of Scope (deferred to subsequent stories)

- Quota check (max 3 documents per user) → **STORY-10**
- Rate limit (5 uploads/hour via Redis) → **STORY-10**
- Save PDF to MinIO `manual-temp` bucket → **STORY-10**
- Celery task enqueue → **STORY-11**
- Frontend `UploadPanel` component → **STORY-20**
