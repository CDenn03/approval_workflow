from sqlalchemy.ext.asyncio import AsyncSession

from app.workflow.requests.models import ApprovalRequest
from app.workflow.requests.queries import request_resolved_fields
from app.workflow.requests.schemas import RequestResponse


async def request_response(
    session: AsyncSession, request: ApprovalRequest
) -> RequestResponse:
    resolved = await request_resolved_fields(session, request)
    return RequestResponse(
        id=request.id,
        module_id=request.module_id,
        module_slug=resolved["module_slug"],
        module_name=resolved["module_name"],
        record_id=request.record_id,
        request_type=request.request_type,
        old_data=request.old_data,
        new_data=request.new_data,
        payload_schema_version=request.payload_schema_version,
        base_record_version=request.base_record_version,
        unique_key=request.unique_key,
        request_reason=request.request_reason,
        decision_reason=request.decision_reason,
        status=request.status,
        rejection_count=request.rejection_count,
        rejection_limit=request.rejection_limit,
        is_resubmittable=resolved["is_resubmittable"],
        request_revision_count=request.request_revision_count,
        current_step=request.current_step,
        is_last_step=resolved["is_last_step"],
        total_steps=resolved["total_steps"],
        current_step_name=resolved["current_step_name"],
        step_plan=list(request.step_plan or []),
        created_on=request.created_on,
        submitted_on=request.submitted_on,
        updated_on=request.updated_on,
        requested_by_id=request.requested_by_id,
        requested_by_name=resolved["requested_by_name"],
        reviewed_by_id=request.reviewed_by_id,
        reviewed_by_name=resolved["reviewed_by_name"],
        reviewed_on=request.reviewed_on,
    )
