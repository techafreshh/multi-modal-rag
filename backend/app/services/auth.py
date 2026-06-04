from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User


class AuthService:
    async def find_or_create_user(
        self,
        session: AsyncSession,
        github_id: str,
        email: str | None,
        name: str | None,
    ) -> User:
        result = await session.execute(
            select(User).where(User.github_id == github_id)
        )
        user = result.scalar_one_or_none()
        if user is not None:
            return user

        user = User(github_id=github_id, email=email, name=name)
        session.add(user)
        await session.flush()
        return user


auth_service = AuthService()
