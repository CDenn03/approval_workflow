from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

_TRANSACTION_WRAPPER = re.compile(
    r"^\s*BEGIN\s*;\s*|\s*COMMIT\s*;\s*$",
    re.IGNORECASE | re.MULTILINE,
)


def execute_sql_script(connection: Connection, path: Path) -> None:
    sql = _TRANSACTION_WRAPPER.sub("", path.read_text())
    driver_connection = connection.connection.driver_connection
    driver_connection.execute(sql)


def violates_constraint(error: IntegrityError, name: str) -> bool:
    diagnostic = getattr(error.orig, "diag", None)
    constraint = getattr(diagnostic, "constraint_name", None)
    if constraint is not None:
        return constraint == name
    return name in str(error.orig)
