from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.identity.models import User


async def user_name_map(session: AsyncSession, *user_ids: int | None) -> dict[int, str]:
    ids = {uid for uid in user_ids if uid is not None}
    if not ids:
        return {}
    rows = await session.scalars(select(User).where(User.id.in_(ids)))
    return {row.id: row.name for row in rows}
