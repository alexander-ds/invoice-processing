from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, SmallInteger, String, Text, UniqueConstraint, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Invoice(Base):
    __tablename__ = "invoices"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    invoice_number: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    locked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    lock_token: Mapped[str | None] = mapped_column(String(36), nullable=True)
    attempts: Mapped[int] = mapped_column(nullable=False, default=0)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    signed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class InvoiceSignatureRequest(Base):
    __tablename__ = "invoice_signature_requests"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), unique=True, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    provider_response: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    lock_owner: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lock_token: Mapped[str | None] = mapped_column(String(36), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True)
    attempts: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True)
    provider_reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    provider_request_state: Mapped[str] = mapped_column(String(32), nullable=False, default="not_sent")
    provider_idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True)

    created_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, server_default=func.now(), onupdate=func.now())


class InvoiceSignatureAttempt(Base):
    __tablename__ = "invoice_signature_attempts"
    __table_args__ = (
        UniqueConstraint("invoice_signature_request_id", "attempt_no", name="isr_attempt_unique"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    invoice_signature_request_id: Mapped[int] = mapped_column(
        ForeignKey("invoice_signature_requests.id", ondelete="CASCADE"), nullable=False
    )
    invoice_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    attempt_no: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    lock_owner: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lock_token: Mapped[str | None] = mapped_column(String(36), nullable=True)
    provider_idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    provider_request_state_before: Mapped[str | None] = mapped_column(String(32), nullable=True)
    provider_request_state_after: Mapped[str | None] = mapped_column(String(32), nullable=True)
    result_state: Mapped[str] = mapped_column(String(32), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    provider_reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    provider_response_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(3), nullable=True, server_default=func.now(), onupdate=func.now())


class OutboxEvent(Base):
    __tablename__ = "outbox_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    event_uuid: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    available_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    attempts: Mapped[int] = mapped_column(nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
