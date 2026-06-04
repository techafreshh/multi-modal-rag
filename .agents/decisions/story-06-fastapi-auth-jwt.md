# Decision Log & Implementation Postmortem: story-06-fastapi-auth-jwt

- **Date**: 2026-06-04
- **Branch**: `feature/story-06-fastapi-auth-jwt`
- **Report Path**: `.agents/reports/story-06-fastapi-auth-jwt-report.md`

## 1. Summary of Implementation

Implemented a backend JWT verification dependency for FastAPI that validates Auth.js v5 tokens from the Next.js frontend, extracts GitHub user identity, and auto-syncs users into PostgreSQL. The feature required changes across the full stack: disabling JWT encryption on the frontend (custom JWS-only encode/decode using `jose`), adding a shared `nextauth_secret` config to the backend, creating an auth service for user find-or-create, and building a `get_current_user()` FastAPI dependency using `python-jose`.

## 2. Key Decisions & Rationale

1. **Custom JWT encode/decode instead of default Auth.js encryption**: Auth.js v5 encrypts JWTs by default (JWE/A256GCM), which `python-jose` cannot decrypt. We switched to plain JWS (HS256 signing only) via custom `encode`/`decode` functions in `frontend/lib/auth.ts`. Security is maintained because the JWT is still signed and transmitted via HTTP-only cookie.

2. **User sync inside the dependency (not middleware)**: The `get_current_user()` dependency handles both JWT verification AND user DB sync in one call. This keeps routers thin — they just `Depends(get_current_user)` and get a `User` object. Rationale: fewer moving parts, simpler mental model for route authors.

3. **Session managed by caller pattern**: `find_or_create_user` flushes but does NOT commit. The session lifecycle is managed by the `get_session()` dependency. This follows the existing `engine.py` pattern where the session context manager handles commit/rollback.

4. **`extra = "ignore"` on Settings Config**: The root `.env` file contains frontend-specific variables (`NEXTAUTH_URL`, `GITHUB_CLIENT_ID`, etc.) that aren't in the backend `Settings` class. Without this, pydantic-settings raises validation errors when loading the `.env` from the project root during tests.

5. **`jose` as explicit frontend dependency**: `jose` was not a transitive dependency of `next-auth@5.0.0-beta.31`, so it was installed explicitly. This ensures the JWT encode/decode functions have a stable, version-controlled dependency.

6. **`aiosqlite` for test database**: Used in-memory SQLite for tests instead of requiring a running PostgreSQL. The `find_or_create_user` method uses standard SQLAlchemy ORM ops that work on both SQLite and PostgreSQL.

## 3. Errors & Roadblocks Encountered

1. **TypeScript type error on `secret` parameter**: The Auth.js `jwt.encode`/`jwt.decode` callbacks pass `secret` as `string | string[]`, but `jose` functions expect `string`. Error: `Argument of type 'string | string[]' is not assignable to parameter of type 'string'`. This appeared on lines 34-35 of `auth.ts`.

2. **Pydantic Settings validation error with extra env vars**: When running tests, the `.env` file at project root was loaded by pydantic-settings, which raised `ValidationError: Extra inputs are not permitted` for `NEXTAUTH_URL`, `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, and `COPILOT_RUNTIME_URL`.

3. **FastAPI can't create Pydantic field from SQLAlchemy model**: Using `async def _test(user: User = get_current_user)` caused `FastAPIError: Invalid args for response field! Hint: check that <class 'app.db.models.User'> is a valid Pydantic field type`. Even `response_model=None` didn't help because FastAPI still tried to validate the parameter type.

4. **`get_current_user.__wrapped__` AttributeError**: Initial test code tried `app.dependency_overrides[get_current_user.__wrapped__]` which doesn't exist on FastAPI dependencies.

5. **JWT secret mismatch in tests**: Tests created tokens with `TEST_NEXTAUTH_SECRET` but `get_current_user` used `settings.nextauth_secret` (empty string `""`). All token validation tests returned 401.

6. **`jose` not installed in frontend**: `find frontend/node_modules -name "jose" -type d` returned nothing. Had to explicitly `npm install jose`.

7. **No Docker or pip available**: Docker Desktop WSL integration wasn't configured, and `python3 -m ensurepip` wasn't available. Had to use `uv` (Astral's package manager) to create a venv and install minimal test dependencies.

8. **`aiosqlite` not in requirements.txt**: Needed for in-memory SQLite test database but wasn't listed as a dependency.

## 4. Workarounds & Resolutions

1. **TypeScript `secret` type**: Cast `secret as string` in both `encode` and `decode` callback wrappers: `encode(token as Record<string, unknown>, secret as string)`.

2. **Pydantic Settings extra vars**: Added `extra = "ignore"` to the `Settings.Config` class so unrecognized env vars are silently ignored.

3. **FastAPI User model as parameter**: Changed from `user: User = get_current_user` to `user: User = Depends(get_current_user)` and used `response_model=None` on the endpoint decorator. Created a helper function `_create_test_app()` to avoid repeating this pattern.

4. **`__wrapped__` AttributeError**: Removed the line entirely. Used `app.dependency_overrides[get_session]` to override the session dependency instead.

5. **JWT secret mismatch**: Added `settings.nextauth_secret = TEST_NEXTAUTH_SECRET` at the start of each test that needs JWT validation. This mutates the global settings object for the test duration.

6. **`jose` missing**: Ran `npm install jose` in the frontend directory.

7. **No Docker/pip**: Used `uv venv .venv-backend --python 3.14` and `uv pip install` with a minimal set of dependencies (fastapi, sqlalchemy, python-jose, pydantic-settings, pytest, pytest-asyncio, aiosqlite, httpx, fakeredis, qdrant-client).

8. **`aiosqlite` missing**: Added `aiosqlite>=0.20.0` to `backend/requirements.txt`.

## 5. What Went Right & What Went Wrong

### What Went Right
- The auth service (`auth.py`) and dependency (`dependencies.py`) were clean on first implementation — no logic errors.
- All 3 `TestAuthService` tests passed immediately.
- Both `TestJWTDecoding` tests passed immediately.
- Frontend `encode`/`decode` implementation was correct after the type cast fix.
- The overall architecture (dependency pattern, session management, user sync) was sound and didn't require redesign.
- `uv` was available and saved significant time vs. trying to get Docker working.

### What Went Wrong
- **Test infrastructure consumed most of the debugging time.** The 6 `TestGetCurrentUser` tests all failed initially due to a cascade of issues (response model, `__wrapped__`, secret mismatch). The actual implementation code was correct from the start.
- **Environment tooling gaps**: No Docker, no pip, no sudo. Required creative use of `uv` as an alternative.
- **FastAPI + SQLAlchemy model testing is non-obvious**: FastAPI's insistence on creating Pydantic models from type annotations is a known footgun when using SQLAlchemy models as dependency return types.
- **The `extra = "ignore"` fix was not in the original plan**: This was a discovered issue during test execution, suggesting the plan didn't account for the `.env` file at the project root being loaded by the backend config.

## 6. Lessons Learned & Recommendations

1. **Test infrastructure should be validated early.** The plan's Task 6 (test fixtures) should include a quick smoke test to confirm fixtures load before writing actual tests. The `pytest tests/test_auth.py --co` validation step was insufficient because it only checks collection, not execution.

2. **FastAPI dependencies returning non-Pydantic models need `Depends()` syntax.** Always use `user: User = Depends(get_current_user)` rather than `user: User = get_current_user` when the return type isn't a Pydantic model. Document this in AGENTS.md.

3. **Global settings mutation in tests is fragile.** Consider using `unittest.mock.patch` or a pytest fixture that yields a patched settings object and restores it. The current approach (`settings.nextauth_secret = X`) works but leaks state between tests.

4. **The `.env` loading behavior of pydantic-settings should be documented.** If the backend's `env_file = ".env"` resolves to the project root `.env`, the `extra = "ignore"` is essential. Consider adding `env_file = ".env"` only in development and using explicit env var loading in production.

5. **`uv` is a reliable fallback when Docker/pip are unavailable.** Add a note to AGENTS.md about using `uv` for local test execution.

6. **The `jose` package should be explicitly listed in `package.json`.** Don't rely on transitive dependencies for crypto libraries.
