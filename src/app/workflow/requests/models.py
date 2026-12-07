from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ApprovalRequest(Base):
    __tablename__ = "approval_requests"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    module_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("modules.id"), nullable=False
    )
    record_id: Mapped[int | None] = mapped_column(BigInteger)
    request_type: Mapped[str] = mapped_column(Text, nullable=False)
    old_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    new_data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    payload_schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    base_record_version: Mapped[int | None] = mapped_column(Integer)
    unique_key: Mapped[str] = mapped_column(Text, nullable=False)
    request_reason: Mapped[str | None] = mapped_column(Text)
    decision_reason: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    rejection_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rejection_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    request_revision_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1
    )
    current_step: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    step_plan: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    created_on: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    submitted_on: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_on: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    requested_by_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id"), nullable=False
    )
    reviewed_by_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id")
    )
    reviewed_on: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ApprovalStepDecision(Base):
    __tablename__ = "approval_step_decisions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    approval_request_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("approval_requests.id"), nullable=False
    )
    step_number: Mapped[int] = mapped_column(Integer, nullable=False)
    request_revision_count: Mapped[int] = mapped_column(Integer, nullable=False)
    decision: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    decided_by_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id"), nullable=False
    )
    decided_on: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ApprovalHistory(Base):
    __tablename__ = "approval_history"

    # Partitioned by acted_on; PK is (id, acted_on). id still comes from
    # the shared sequence and stays unique in practice.
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    approval_request_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("approval_requests.id"), nullable=False
    )
    action: Mapped[str] = mapped_column(Text, nullable=False)
    from_status: Mapped[str | None] = mapped_column(Text)
    to_status: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    request_revision_count: Mapped[int] = mapped_column(Integer, nullable=False)
    step_decision_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("approval_step_decisions.id")
    )
    data_snapshot: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True)
    )
    acted_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    acted_on: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        primary_key=True,
        nullable=False,
        server_default=func.now(),
    )


class Comment(Base):
    __tablename__ = "comments"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    approval_request_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("approval_requests.id"), nullable=False
    )
    request_revision_count: Mapped[int] = mapped_column(Integer, nullable=False)
    comment: Mapped[str] = mapped_column(Text, nullable=False)
    created_by_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id"), nullable=False
    )
    created_on: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
