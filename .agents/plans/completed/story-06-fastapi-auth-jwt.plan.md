# Plan: Build FastAPI Auth Dependency with JWT Verification

## Summary

Create a backend JWT verification dependency that validates Auth.js v5 tokens from the frontend, extracts GitHub user identity, and auto-syncs users into PostgreSQL. This involves disabling JWT encryption on the frontend (custom JWS-only encode/decode), adding a `nextauth_secret` config to the backend, creating an auth service for user find-or-create, and building a `get_current_user()` FastAPI dependency using `python-jose`.

## User Story

As a backend service
I want to verify JWT tokens from the frontend
So that only authenticated users can access protected endpoints

## Metadata

| Field | Value |
|-------|-------|
| Type | NEW_CAPABILITY |
| Complexity | MEDIUM |
| Systems Affected | Frontend auth config, Backend config, Backend auth service, Backend dependencies |
| Jira Issue | STORY-06 |

---

## Patterns to Follow

### Service Module Pattern
```python
# SOURCE: backend/app/services/redis_client.py:6-64
class RedisClient:
    def __init__(self) -> None:
        self._pool: aioredis.ConnectionPool | None = None
        self._client: aioredis.Redis | None = None
        self._ready: bool = False

    async def connect(self) -> None:
        ...
        self._ready = True

    def _ensure_connected(self) -> aioredis.Redis:
        if not self._ready or self._client is None:
            raise RuntimeError("Redis client not connected")
        return self._client

redis_client = RedisClient()
```
Services are module-level singleton classes with typed methods and `_ensure_*` guards.

### Session Factory / Dependency Pattern
```python
# SOURCE: backend/app/db/engine.py:20-22
async def get_session() -> AsyncSession:
    async with AsyncSessionFactory() as session:
        yield session
```
FastAPI dependencies use `async def ... yield` for resource lifecycle.

### Error Response Pattern
```python
# SOURCE: AGENTS.md:163
# Structured error responses: {"detail": "message"}
# Standard FastAPI HTTPException pattern
```

### Test Fixture Pattern
```python
# SOURCE: backend/tests/conftest.py:9-19
@pytest_asyncio.fixture
async def redis_client():
    fake = fakeredis.FakeRedis(decode_responses=True)
    client = RedisClient()
    client._client = fake
    client._ready = True
    yield client
    client._ready = False
    if client._client:
        await client._client.aclose()
        client._client = None
```
Fixtures inject fakes by replacing internal attributes, yield, then clean up.

### Test Class Pattern
```python
# SOURCE: backend/tests/test_qdrant_setup.py:9-16
class TestCollectionCreation:
    async def test_creates_collection_with_768_dim_cosine(self, qdrant_client: QdrantClientWrapper):
        info = await qdrant_client.get_client().get_collection(collection_name="manual_chunks")
        vectors = info.config.params.vectors
        assert vectors.size == 768
```
Tests grouped by class (logical concerns). Async methods. No `@pytest.mark.asyncio` needed (`asyncio_mode = auto`).

### User Model Pattern
```python
# SOURCE: backend/app/db/models.py:11-32
class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    github_id: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
```
User lookup is by `github_id` (unique, indexed).

---

## Files to Change

| File | Action | Purpose |
|------|--------|---------|
| `backend/app/config.py` | UPDATE | Add `nextauth_secret` setting |
| `docker-compose.yml` | UPDATE | Forward `NEXTAUTH_SECRET` to backend service |
| `frontend/lib/auth.ts` | UPDATE | Disable JWT encryption (custom JWS-only encode/decode) |
| `backend/app/services/auth.py` | CREATE | Auth service: find-or-create user by `github_id` |
| `backend/app/dependencies.py` | CREATE | `get_current_user()` FastAPI dependency |
| `backend/app/main.py` | UPDATE | No changes needed (routers added in future stories) |
| `backend/tests/conftest.py` | UPDATE | Add DB session fixture and JWT token helper |
| `backend/tests/test_auth.py` | CREATE | Tests for auth service and dependency |

---

## Tasks

Execute in order. Each task is atomic and verifiable.

### Task 1: Add `nextauth_secret` to Backend Config

- **File**: `backend/app/config.py`
- **Action**: UPDATE
- **Implement**: Add `nextauth_secret: str = ""` field to the `Settings` class, after the existing `langfuse_host` field (line 23). This is the shared secret used to verify Auth.js JWTs.
- **Validate**: `python -c "from app.config import settings; print(settings.nextauth_secret)"` from `backend/` directory

### Task 2: Forward `NEXTAUTH_SECRET` to Backend in Docker Compose

- **File**: `docker-compose.yml`
- **Action**: UPDATE
- **Implement**: Add `- NEXTAUTH_SECRET=${NEXTAUTH_SECRET}` to the `backend` service `environment` section (after the existing `LANGFUSE_HOST` line, around line 42). Also add to `celery-worker` service for consistency.
- **Validate**: `docker compose config | grep NEXTAUTH_SECRET` shows it in both services

### Task 3: Disable JWT Encryption in Frontend Auth Config

- **File**: `frontend/lib/auth.ts`
- **Action**: UPDATE
- **Implement**: Add custom `encode` and `decode` functions to the NextAuth config that use JWS (HS256 signing only, no JWE encryption). Import `SignJWT` and `jwtVerify` from `jose`. The `encode` function signs with HS256; the `decode` function verifies with HS256. This produces plain signed JWTs that `python-jose` can decode on the backend.
- **Mirror**: Auth.js v5 custom encode/decode pattern (https://authjs.dev/guides/basics/custom-jwt-encode-decode)
- **Validate**: `node ./node_modules/typescript/bin/tsc --noEmit` from `frontend/`

### Task 4: Create Auth Service

- **File**: `backend/app/services/auth.py`
- **Action**: CREATE
- **Implement**: Create `AuthService` class with `async def find_or_create_user(session: AsyncSession, github_id: str, email: str | None, name: str | None) -> User` method. Logic: query `SELECT * FROM users WHERE github_id = :github_id`. If found, return it. If not, create a new `User(github_id=..., email=..., name=...)`, add to session, flush, and return. Do NOT commit (let the calling code manage transaction boundaries).
- **Mirror**: `backend/app/services/redis_client.py` - singleton pattern with typed async methods
- **Validate**: `python -c "from app.services.auth import AuthService"` from `backend/`

### Task 5: Create `get_current_user()` Dependency

- **File**: `backend/app/dependencies.py`
- **Action**: CREATE
- **Implement**: Create `async def get_current_user(authorization: str = Header(...), session: AsyncSession = Depends(get_session)) -> User` dependency. Steps:
  1. Extract token from `Authorization: Bearer <token>` header (split on space, validate prefix)
  2. Decode JWT using `jose.jwt.decode(token, settings.nextauth_secret, algorithms=["HS256"])` from `python-jose`
  3. Extract `github_id` (required), `email`, `name` from payload. `github_id` is in the custom claim; `sub` is the Auth.js user ID; `email` and `name` are standard claims.
  4. Call `AuthService.find_or_create_user(session, github_id, email, name)` to sync user
  5. Return the `User` instance
  6. On any error (invalid token, expired, missing header), raise `HTTPException(status_code=401, detail="Invalid or expired authentication token")`
- **Mirror**: `backend/app/db/engine.py:20-22` - async generator with `Depends()`
- **Validate**: `python -c "from app.dependencies import get_current_user"` from `backend/`

### Task 6: Add Test Fixtures

- **File**: `backend/tests/conftest.py`
- **Action**: UPDATE
- **Implement**: Add two new fixtures:
  1. `db_session` fixture: Create an in-memory SQLite async engine (or use `AsyncSession` with a test PostgreSQL if available). For simplicity, use `aiosqlite` with `sqlite+aiosqlite:///:memory:`. Create all tables from `Base.metadata`, yield session, then drop all tables. Alternatively, mock the session with a simple in-memory approach.
  2. `make_test_token` fixture: A factory fixture that returns a function `make_test_token(github_id="12345", email="test@example.com", name="Test User") -> str`. Uses `jose.jwt.encode()` with the same `NEXTAUTH_SECRET` test value to create valid JWTs for testing.
- **Mirror**: `backend/tests/conftest.py:9-19` - inject fakes, yield, cleanup
- **Validate**: `pytest tests/test_auth.py --co` (collect only) succeeds

### Task 7: Create Auth Tests

- **File**: `backend/tests/test_auth.py`
- **Action**: CREATE
- **Implement**: Test classes:
  - `TestAuthService`: Test `find_or_create_user` creates new user, returns existing user, handles nullable email/name
  - `TestGetCurrentUser`: Test valid token returns user, invalid token raises 401, expired token raises 401, missing header raises 401, new user auto-created in DB, existing user returned without duplication
  - `TestJWTDecoding`: Test token with all claims decodes correctly, token without optional claims still works
- **Mirror**: `backend/tests/test_qdrant_setup.py` - class grouping, async methods, assert patterns
- **Validate**: `pytest tests/test_auth.py -v` passes all tests

### Task 8: Verify End-to-End

- **File**: N/A (validation only)
- **Action**: N/A
- **Implement**: Run all backend tests to ensure nothing is broken. Verify the new auth module imports cleanly. Confirm frontend typechecks.
- **Validate**:
  ```bash
  cd backend && pytest -v
  cd frontend && node ./node_modules/typescript/bin/tsc --noEmit
  ```

---

## Validation

```bash
# Backend tests
cd backend && pytest -v

# Frontend typecheck
cd frontend && node ./node_modules/typescript/bin/tsc --noEmit

# Import check
cd backend && python -c "from app.dependencies import get_current_user; from app.services.auth import AuthService; print('OK')"
```

---

## Acceptance Criteria

- [ ] Given a valid JWT in `Authorization: Bearer <token>` header, when a protected endpoint is called, the user is authenticated and their `user_id` is available
- [ ] Given an invalid or expired JWT, when a protected endpoint is called, the API returns `401 Unauthorized` with a clear error
- [ ] Given a valid token for a new user, when they first access the API, a `User` row is auto-created in PostgreSQL with their GitHub info
- [ ] Given a valid token, when the same user calls again, their existing `User` row is returned (not duplicated)
- [ ] All tests pass (`pytest -v`)
- [ ] Frontend typechecks (`tsc --noEmit`)
- [ ] No code comments in any new/modified files

---

## Key Design Decisions

1. **JWT encryption disabled** via custom `encode`/`decode` in `frontend/lib/auth.ts`. Auth.js v5 encrypts by default (JWE/A256GCM). We switch to plain JWS (HS256) so `python-jose` can decode on the backend. The JWT is still signed and in an HTTP-only cookie — security is maintained.

2. **User sync in dependency** (not a separate middleware). The `get_current_user()` dependency handles both JWT verification AND user DB sync in one call. This keeps routers thin — they just `Depends(get_current_user)` and get a `User` object.

3. **Session managed by caller**. The `find_or_create_user` service method does NOT commit — it flushes only. The session lifecycle is managed by the `get_session()` dependency. This follows the existing pattern where the session context manager handles commit/rollback.

4. **`python-jose`** (already in requirements.txt). No new dependencies needed on the backend.

---

## Risks

| Risk | Mitigation |
|------|------------|
| Auth.js v5 JWT structure changes between beta versions | Pin `next-auth@5.0.0-beta.31` (already done). Decode is defensive — missing claims raise 401. |
| SQLite in tests vs PostgreSQL in production (different SQL dialects) | Use PostgreSQL-specific types only in models, not in test queries. The `find_or_create_user` uses standard SQLAlchemy ORM ops which work on both. |
| `NEXTAUTH_SECRET` not set in backend env | Default to `""` in config; JWT decode will fail with clear error. Docker Compose forwarding ensures it's set in dev/prod. |
