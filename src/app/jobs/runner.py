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

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.identity.maintenance import cleanup_auth_state
from app.jobs import service
from app.workflow.drafts.cleanup import cleanup_stale_drafts
from app.workflow.requests.expiry import expire_stale_requests


async def _run(command: str, *, execute_prune: bool) -> dict:
    settings = get_settings()
    url = settings.database_url
    if command == "prune" and execute_prune:
        if not settings.maintenance_database_url:
            raise ValueError("MAINTENANCE_DATABASE_URL is required for prune --execute")
        url = settings.maintenance_database_url

    engine = create_async_engine(url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            if command == "expire":
                result = await expire_stale_requests(session)
                result["auth_cleanup"] = await cleanup_auth_state(session)
                return result
            if command == "cleanup-drafts":
                return await cleanup_stale_drafts(session)
            if command == "ensure-partitions":
                return await service.ensure_history_partitions(session)
            if command == "prune":
                return await service.prune_history_partitions(
                    session, execute=execute_prune, allow_execute=execute_prune
                )
            raise ValueError(f"Unknown command: {command}")
    finally:
        await engine.dispose()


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
