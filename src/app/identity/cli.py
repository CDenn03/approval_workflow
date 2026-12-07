"""Provision the first identity administrator from a trusted operator shell."""

import argparse
import asyncio

from pydantic import ValidationError
from sqlalchemy import select, text

from app.core.database import SessionLocal
from app.core.errors import DomainError
from app.identity import admin
from app.identity.credentials import issue_credential_token
from app.identity.models import AccessRight, Role, User
from app.identity.permissions import Permission
from app.identity.schemas import ProvisionUser


async def bootstrap(args: argparse.Namespace) -> str:
    async with SessionLocal() as session:
        await session.execute(text("SELECT pg_advisory_xact_lock(48104501)"))
        active_admin = await session.scalar(
            select(User.id)
            .join(AccessRight, AccessRight.role_id == User.role_id)
            .where(
                User.is_enabled.is_(True),
                User.deleted_at.is_(None),
                AccessRight.permission_code == Permission.IDENTITY_MANAGE,
            )
            .limit(1)
        )
        if active_admin is not None:
            raise DomainError("An active identity administrator already exists")

        role = await session.scalar(
            select(Role).where(Role.code == "identity-admin").with_for_update()
        )
        assert role is not None
        if (
            await session.get(AccessRight, (role.id, Permission.IDENTITY_MANAGE))
            is None
        ):
            session.add(
                AccessRight(role_id=role.id, permission_code=Permission.IDENTITY_MANAGE)
            )
            role.grant_version += 1
        body = ProvisionUser(
            name=args.name,
            username=args.username,
            email=args.email,
            role_id=role.id,
            existing_user_id=args.existing_user_id,
        )
        pending = await session.scalar(
            select(User).where(User.username == body.username).with_for_update()
        )
        if (
            pending
            and pending.role_id == role.id
            and pending.deleted_at is None
            and not pending.password_hash
        ):
            token = await issue_credential_token(session, pending)
            await session.commit()
            return token
        _, token = await admin.provision(session, body, actor_id=None)
        return token


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", required=True)
    parser.add_argument("--username", required=True)
    parser.add_argument("--email")
    parser.add_argument("--existing-user-id", type=int)
    args = parser.parse_args()
    try:
        print(asyncio.run(bootstrap(args)))
    except (DomainError, ValidationError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
