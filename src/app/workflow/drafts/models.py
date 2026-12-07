from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class ApprovalDraft(Base):
    __tablename__ = "approval_drafts"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    module_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("modules.id"), nullable=False
    )
    owner_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id"), nullable=False
    )
    request_type: Mapped[str] = mapped_column(Text, nullable=False)
    record_id: Mapped[int | None] = mapped_column(BigInteger)
    base_record_version: Mapped[int | None] = mapped_column(Integer)
    old_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    new_data: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    payload_schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    request_reason: Mapped[str | None] = mapped_column(Text)
    source_request_id: Mapped[int | None] = mapped_column(BigInteger)
    created_on: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_on: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    collaborators: Mapped[list["ApprovalDraftCollaborator"]] = relationship(
        back_populates="draft",
        cascade="all, delete-orphan",
    )


class ApprovalDraftCollaborator(Base):
    __tablename__ = "approval_draft_collaborators"

    draft_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("approval_drafts.id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id"), primary_key=True
    )
    added_by_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id"), nullable=False
    )
    added_on: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    draft: Mapped[ApprovalDraft] = relationship(back_populates="collaborators")
