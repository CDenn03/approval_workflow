from enum import StrEnum


class Permission(StrEnum):
    DRAFT_MANAGE = "draft.manage"
    REQUEST_SUBMIT = "request.submit"
    REQUEST_VIEW = "request.view"
    REQUEST_DECIDE = "request.decide"
    REQUEST_EDIT = "request.edit"
    REQUEST_WITHDRAW = "request.withdraw"
    REQUEST_RESUBMIT = "request.resubmit"
    REQUEST_DISCARD = "request.discard"
    COMMENT_VIEW = "comment.view"
    COMMENT_CREATE = "comment.create"
    MODULE_CONFIGURE = "module.configure"
    JOBS_RUN = "jobs.run"


def step_decide_permission(module_slug: str, step_name: str) -> str:
    """Per-step decide token: request.decide.<module>.<step_name>."""
    return f"request.decide.{module_slug}.{step_name}"
