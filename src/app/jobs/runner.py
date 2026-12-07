"""Scheduled / privileged job entrypoints.

Usage:
  python -m app.jobs.runner expire
  python -m app.jobs.runner cleanup-drafts
  python -m app.jobs.runner ensure-partitions
  python -m app.jobs.runner prune --execute
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.identity.service import cleanup_auth_state
from app.jobs import service


def _session_factory(url: str) -> async_sessionmaker[AsyncSession]:
    engine = create_async_engine(url, pool_pre_ping=True)
    return async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def _run(command: str, *, execute_prune: bool) -> dict:
    settings = get_settings()
    actor = service.SYSTEM_JOBS_ACTOR

    if command == "prune":
        url = settings.maintenance_database_url or settings.database_url
        factory = _session_factory(url)
        async with factory() as session:
            return await service.prune_history_partitions(
                session,
                actor,
                execute=execute_prune,
                allow_execute=execute_prune,
            )

    factory = _session_factory(settings.database_url)
    async with factory() as session:
        if command == "expire":
            result = await service.expire_stale_requests(session, actor)
            result["auth_cleanup"] = await cleanup_auth_state(session)
            return result
        if command == "cleanup-drafts":
            return await service.cleanup_stale_drafts(session, actor)
        if command == "ensure-partitions":
            return await service.ensure_history_partitions(session, actor)
        raise ValueError(f"Unknown command: {command}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Approval workflow jobs")
    parser.add_argument(
        "command",
        choices=["expire", "cleanup-drafts", "ensure-partitions", "prune"],
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="For prune only: drop partitions (requires maintenance DB role)",
    )
    args = parser.parse_args(argv)

    if args.execute and args.command != "prune":
        parser.error("--execute is only valid with prune")

    result = asyncio.run(_run(args.command, execute_prune=args.execute))
    print(json.dumps(result, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
