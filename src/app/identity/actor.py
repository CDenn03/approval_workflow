from dataclasses import dataclass
from uuid import UUID

from app.core.errors import DomainError
from app.identity.permissions import Permission


@dataclass(frozen=True, slots=True)
class Actor:
    id: int
    name: str
    permissions: frozenset[Permission]
    scoped_permissions: frozenset[str]
    session_id: UUID | None = None

    def require(self, permission: Permission) -> None:
        if permission not in self.permissions:
            raise DomainError(
                status_code=403,
                message=f"Missing permission: {permission}",
            )
