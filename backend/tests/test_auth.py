import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.engine import get_session
from app.db.models import User
from app.dependencies import get_current_user
from app.services.auth import auth_service

from .conftest import TEST_NEXTAUTH_SECRET


class TestAuthService:
    async def test_creates_new_user(self, db_session: AsyncSession):
        user = await auth_service.find_or_create_user(
            session=db_session,
            github_id="99999",
            email="new@example.com",
            name="New User",
        )
        assert user.github_id == "99999"
        assert user.email == "new@example.com"
        assert user.name == "New User"
        assert user.id is not None

    async def test_returns_existing_user(self, db_session: AsyncSession):
        user1 = await auth_service.find_or_create_user(
            session=db_session,
            github_id="11111",
            email="first@example.com",
            name="First",
        )
        user2 = await auth_service.find_or_create_user(
            session=db_session,
            github_id="11111",
            email="second@example.com",
            name="Second",
        )
        assert user1.id == user2.id
        assert user2.email == "first@example.com"

    async def test_handles_nullable_email_and_name(self, db_session: AsyncSession):
        user = await auth_service.find_or_create_user(
            session=db_session,
            github_id="22222",
            email=None,
            name=None,
        )
        assert user.github_id == "22222"
        assert user.email is None
        assert user.name is None


def _create_test_app(db_session: AsyncSession) -> FastAPI:
    from app.errors import AppError
    from fastapi.responses import JSONResponse

    app = FastAPI()

    async def _mock_session():
        yield db_session

    @app.exception_handler(AppError)
    async def _app_error_handler(request, exc: AppError):
        body = {
            "detail": exc.message,
            "code": exc.code.value,
            "retry_after": exc.retry_after,
        }
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else {}
        return JSONResponse(status_code=exc.status_code, content=body, headers=headers)

    app.dependency_overrides[get_session] = _mock_session

    @app.get("/test-auth", response_model=None)
    async def _test(user: User = Depends(get_current_user)):
        return {"github_id": user.github_id, "email": user.email}

    return app


class TestGetCurrentUser:
    async def test_valid_token_returns_user(self, db_session: AsyncSession, make_test_token):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token(github_id="12345", email="test@example.com", name="Test User")
        app = _create_test_app(db_session)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/test-auth",
                headers={"Authorization": f"Bearer {token}"},
            )

        assert response.status_code == 200
        data = response.json()
        assert data["github_id"] == "12345"
        assert data["email"] == "test@example.com"

    async def test_invalid_token_raises_401(self, db_session: AsyncSession):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        app = _create_test_app(db_session)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/test-auth",
                headers={"Authorization": "Bearer invalid-token-here"},
            )

        assert response.status_code == 401

    async def test_expired_token_raises_401(self, db_session: AsyncSession):
        from jose import jwt

        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = jwt.encode(
            {"github_id": "12345", "exp": 0},
            TEST_NEXTAUTH_SECRET,
            algorithm="HS256",
        )
        app = _create_test_app(db_session)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/test-auth",
                headers={"Authorization": f"Bearer {token}"},
            )

        assert response.status_code == 401

    async def test_missing_header_raises_422(self, db_session: AsyncSession):
        app = _create_test_app(db_session)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/test-auth")

        assert response.status_code == 422

    async def test_new_user_auto_created(self, db_session: AsyncSession, make_test_token):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        token = make_test_token(github_id="auto-create-999", email="auto@test.com", name="Auto")
        app = _create_test_app(db_session)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/test-auth",
                headers={"Authorization": f"Bearer {token}"},
            )

        assert response.status_code == 200
        result = await db_session.execute(
            select(User).where(User.github_id == "auto-create-999")
        )
        db_user = result.scalar_one()
        assert db_user.email == "auto@test.com"

    async def test_existing_user_not_duplicated(self, db_session: AsyncSession, make_test_token):
        settings.nextauth_secret = TEST_NEXTAUTH_SECRET
        await auth_service.find_or_create_user(
            session=db_session,
            github_id="existing-123",
            email="old@example.com",
            name="Old",
        )
        await db_session.commit()

        token = make_test_token(github_id="existing-123", email="new@example.com", name="New")
        app = _create_test_app(db_session)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/test-auth",
                headers={"Authorization": f"Bearer {token}"},
            )

        assert response.status_code == 200
        result = await db_session.execute(
            select(User).where(User.github_id == "existing-123")
        )
        users = result.scalars().all()
        assert len(users) == 1
        assert users[0].email == "old@example.com"


class TestJWTDecoding:
    def test_token_with_all_claims(self, make_test_token):
        from jose import jwt

        token = make_test_token(
            github_id="55555",
            email="decode@test.com",
            name="Decode User",
        )
        payload = jwt.decode(token, TEST_NEXTAUTH_SECRET, algorithms=["HS256"])
        assert payload["github_id"] == "55555"
        assert payload["email"] == "decode@test.com"
        assert payload["name"] == "Decode User"

    def test_token_without_optional_claims(self):
        from jose import jwt

        token = jwt.encode(
            {"github_id": "66666", "sub": "66666"},
            TEST_NEXTAUTH_SECRET,
            algorithm="HS256",
        )
        payload = jwt.decode(token, TEST_NEXTAUTH_SECRET, algorithms=["HS256"])
        assert payload["github_id"] == "66666"
        assert payload.get("email") is None
        assert payload.get("name") is None
