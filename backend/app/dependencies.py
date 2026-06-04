from fastapi import Depends, Header, HTTPException
from jose import JWTError, jwt
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.engine import get_session
from app.db.models import User
from app.services.auth import auth_service


async def get_current_user(
    authorization: str = Header(...),
    session: AsyncSession = Depends(get_session),
) -> User:
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Invalid or expired authentication token")

    token = authorization[len("Bearer "):]

    try:
        payload = jwt.decode(token, settings.nextauth_secret, algorithms=["HS256"])
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired authentication token")

    github_id = payload.get("github_id") or payload.get("sub")
    if not github_id:
        raise HTTPException(status_code=401, detail="Invalid or expired authentication token")

    email = payload.get("email")
    name = payload.get("name")

    user = await auth_service.find_or_create_user(
        session=session,
        github_id=str(github_id),
        email=email,
        name=name,
    )
    return user
