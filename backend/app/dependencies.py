from fastapi import Depends, Header, Request
from jose import JWTError, jwt
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.engine import get_session
from app.db.models import User
from app.errors import AppError, ErrorCode
from app.services.auth import auth_service


async def get_current_user(
    request: Request,
    authorization: str = Header(...),
    session: AsyncSession = Depends(get_session),
) -> User:
    if not authorization.startswith("Bearer "):
        raise AppError(ErrorCode.AUTH_MISSING_BEARER, "Invalid or expired authentication token", 401)

    token = authorization[len("Bearer "):]

    try:
        payload = jwt.decode(token, settings.nextauth_secret, algorithms=["HS256"])
    except (JWTError, ValueError):
        raise AppError(ErrorCode.AUTH_INVALID_TOKEN, "Invalid or expired authentication token", 401)

    github_id = payload.get("github_id") or payload.get("sub")
    if not github_id:
        raise AppError(ErrorCode.AUTH_MISSING_CLAIM, "Invalid or expired authentication token", 401)

    email = payload.get("email")
    name = payload.get("name")

    user = await auth_service.find_or_create_user(
        session=session,
        github_id=str(github_id),
        email=email,
        name=name,
    )
    request.state.user_id = user.id
    return user
