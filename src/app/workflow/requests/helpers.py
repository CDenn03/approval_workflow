from __future__ import annotations

from app.identity.permissions import legacy_step_key
from app.workflow.requests.models import ApprovalRequest


def is_last_step(request: ApprovalRequest) -> bool:
    plan = request.step_plan or []
    return len(plan) > 0 and request.current_step == len(plan)


def is_resubmittable(request: ApprovalRequest) -> bool:
    return (
        request.status == "rejected"
        and request.rejection_count < request.rejection_limit
    )


def current_step_name(request: ApprovalRequest) -> str | None:
    if request.status != "pending":
        return None
    plan = request.step_plan or []
    idx = request.current_step - 1
    if 0 <= idx < len(plan):
        entry = plan[idx]
        if isinstance(entry, dict):
            name = entry.get("name")
            return str(name) if name is not None else None
    return None


def current_step_key(request: ApprovalRequest) -> str:
    name = current_step_name(request)
    if name is None:
        return "review"
    step = request.step_plan[request.current_step - 1]
    return step.get("permission_key") or legacy_step_key(name)
