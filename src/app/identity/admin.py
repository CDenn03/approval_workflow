from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import DomainError
from app.identity.accounts import audit, lock_user, revoke_sessions
from app.identity.credentials import invalidate_credentials, issue_credential_token
from app.identity.models import AccessRight, PermissionCode, Role, User
from app.identity.schemas import ProvisionUser


async def require_role(session: AsyncSession, role_id: int) -> Role:
    role = await session.get(Role, role_id)
    if role is None:
        raise DomainError("Role not found", status_code=404)
    return role


async def require_user(session: AsyncSession, user_id: int) -> User:
    user = await lock_user(session, user_id)
    if user is None or user.deleted_at is not None:
        raise DomainError("User not found", status_code=404)
    return user


async def provision(
    session: AsyncSession, body: ProvisionUser, *, actor_id: int | None
) -> tuple[User, str]:
    await require_role(session, body.role_id)
    user = User(name=body.name)
    if body.existing_user_id is not None:
        user = await require_user(session, body.existing_user_id)
        if user.username is not None:
            raise DomainError("User already provisioned", status_code=409)
    else:
        session.add(user)
    user.username = body.username
    user.email = body.email.lower() if body.email else None
    user.role_id = body.role_id
    try:
        await session.flush()
        raw = await issue_credential_token(session, user, actor_id=actor_id)
        audit(session, "user_provisioned", user_id=user.id, actor_id=actor_id)
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise DomainError(
            "Username or email already exists", status_code=409
        ) from error
    return user, raw


async def create_role(session: AsyncSession, code: str, actor_id: int) -> Role:
    role = Role(code=code)
    session.add(role)
    audit(session, "role_created", actor_id=actor_id, detail=code)
    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise DomainError("Role code already exists", status_code=409) from error
    return role


async def replace_grants(
    session: AsyncSession, role_id: int, codes: set[str], actor_id: int
) -> Role:
    role = await session.scalar(
        select(Role)
        .where(Role.id == role_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if role is None:
        raise DomainError("Role not found", status_code=404)
    known = set(
        await session.scalars(
            select(PermissionCode.code).where(PermissionCode.code.in_(codes))
        )
    )
    if codes - known:
        raise DomainError(
            f"Unknown permissions: {', '.join(sorted(codes - known))}", status_code=422
        )
    current = set(
        await session.scalars(
            select(AccessRight.permission_code).where(AccessRight.role_id == role.id)
        )
    )
    if current != codes:
        await session.execute(
            delete(AccessRight).where(
                AccessRight.role_id == role.id,
                AccessRight.permission_code.in_(current - codes),
            )
        )
        session.add_all(
            AccessRight(role_id=role.id, permission_code=code)
            for code in codes - current
        )
        role.grant_version += 1
        audit(session, "role_grants_changed", actor_id=actor_id, detail=role.code)
    await session.commit()
    return role


async def change_user_access(
    session: AsyncSession,
    user_id: int,
    *,
    role_id: int | None,
    is_enabled: bool | None,
    actor_id: int,
) -> User:
    user = await require_user(session, user_id)
    if user.username is None:
        raise DomainError("Provision this user before changing access", status_code=409)
    if role_id is not None and role_id != user.role_id:
        await require_role(session, role_id)
        user.role_id = role_id
        await revoke_sessions(session, user.id)
        audit(session, "user_role_changed", user_id=user.id, actor_id=actor_id)
    if is_enabled is not None:
        if is_enabled and user.password_hash is None:
            raise DomainError(
                "User must activate their credentials first", status_code=409
            )
        user.is_enabled = is_enabled
        if not user.is_enabled:
            await revoke_sessions(session, user.id)
            await invalidate_credentials(session, user.id)
        audit(
            session,
            "user_enabled" if user.is_enabled else "user_disabled",
            user_id=user.id,
            actor_id=actor_id,
        )
    await session.commit()
    return user


async def issue_user_credential(
    session: AsyncSession, user_id: int, *, actor_id: int
) -> tuple[str, str]:
    user = await require_user(session, user_id)
    if user.username is None or (
        user.password_hash is not None and not user.is_enabled
    ):
        raise DomainError(
            "User is unavailable for credential issuance", status_code=409
        )
    purpose = "reset" if user.password_hash else "activate"
    token = await issue_credential_token(session, user, actor_id=actor_id)
    await session.commit()
    return token, purpose
