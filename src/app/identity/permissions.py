from enum import StrEnum
from hashlib import md5


class Permission(StrEnum):
    CARS_VIEW = "cars.view"
    DRAFT_MANAGE = "draft.manage"
    REQUEST_SUBMIT = "request.submit"
    REQUEST_VIEW = "request.view"
    REQUEST_VIEW_ALL = "request.view.all"
    REQUEST_DECIDE = "request.decide"
    REQUEST_EDIT = "request.edit"
    REQUEST_WITHDRAW = "request.withdraw"
    REQUEST_RESUBMIT = "request.resubmit"
    REQUEST_DISCARD = "request.discard"
    COMMENT_VIEW = "comment.view"
    COMMENT_CREATE = "comment.create"
    MODULE_CONFIGURE = "module.configure"
    JOBS_RUN = "jobs.run"
    IDENTITY_MANAGE = "identity.manage"


def step_decide_permission(module_slug: str, step_key: str) -> str:
    return f"request.decide.{module_slug}.{step_key}"


def legacy_step_key(name: str) -> str:
    # Match the SQL migration for pre-existing snapshots.
    return f"legacy_{md5(name.encode(), usedforsecurity=False).hexdigest()}"
