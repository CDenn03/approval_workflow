from app.core.errors import DomainError
from app.identity.actor import Actor
from app.identity.permissions import Permission, step_decide_permission


def can_decide_step(actor: Actor, module_slug: str, step_key: str) -> bool:
    return (
        Permission.REQUEST_DECIDE in actor.permissions
        or step_decide_permission(module_slug, step_key) in actor.scoped_permissions
    )


def require_decide_step(actor: Actor, module_slug: str, step_key: str) -> None:
    if not can_decide_step(actor, module_slug, step_key):
        raise DomainError(
            status_code=403,
            message="Missing permission for this step",
        )


def require_request_type(actor: Actor, module_slug: str, request_type: str) -> None:
    if request_type in {"delete", "restore"}:
        code = f"request.submit.{module_slug}.{request_type}"
        if code not in actor.scoped_permissions:
            raise DomainError(status_code=403, message=f"Missing permission: {code}")


def can_review_module(actor: Actor, module_slug: str) -> bool:
    return can_view_all_requests(actor) or (
        f"request.view.{module_slug}" in actor.scoped_permissions
        or any(
            code.startswith(f"request.decide.{module_slug}.")
            for code in actor.scoped_permissions
        )
    )


def can_view_all_requests(actor: Actor) -> bool:
    return bool(
        {Permission.REQUEST_DECIDE, Permission.REQUEST_VIEW_ALL}.intersection(
            actor.permissions
        )
    )
