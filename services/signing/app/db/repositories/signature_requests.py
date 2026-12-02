from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import and_, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import InvoiceSignatureAttempt, InvoiceSignatureRequest

PENDING = "pending"
PROCESSING = "processing"
COMPLETED = "completed"
FAILED = "failed"
CONTINGENCY = "contingency"
RECONCILIATION_REQUIRED = "reconciliation_required"
FAILED_TERMINAL = "failed_terminal"

PRS_NOT_SENT = "not_sent"
PRS_DISPATCHED = "dispatched"
PRS_PROVIDER_ACCEPTED = "provider_accepted"
PRS_RESPONSE_RECEIVED = "response_received"
PRS_CONFIRMED = "confirmed"
PRS_UNKNOWN = "unknown"

SAFE_RECLAIM_PRS = {PRS_NOT_SENT}
UNCERTAIN_PRS = {PRS_DISPATCHED, PRS_PROVIDER_ACCEPTED, PRS_RESPONSE_RECEIVED, PRS_UNKNOWN}
CLAIMABLE_STATUSES = {PENDING, FAILED, CONTINGENCY}


@dataclass
class SignatureRequestSnapshot:
    id: int
    invoice_id: int
    idempotency_key: str
    status: str
    provider_response: dict[str, Any] | None
    lock_owner: str | None
    lock_token: str | None
    lease_expires_at: datetime | None
    locked_at: datetime | None
    attempts: int
    next_retry_at: datetime | None
    last_error_code: str | None
    last_error: str | None
    completed_at: datetime | None
    provider_reference: str | None
    provider_request_state: str
    provider_idempotency_key: str | None
    dispatched_at: datetime | None


class SignatureRequestRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    @staticmethod
    def utcnow() -> datetime:
        return datetime.now(timezone.utc).replace(tzinfo=None)

    async def get_by_invoice_id(self, invoice_id: int) -> SignatureRequestSnapshot | None:
        row = await self.session.execute(
            select(InvoiceSignatureRequest).where(InvoiceSignatureRequest.invoice_id == invoice_id)
        )
        model = row.scalar_one_or_none()
        return self._snapshot(model) if model else None

    async def create_pending(self, invoice_id: int, idempotency_key: str, provider_idempotency_key: str) -> SignatureRequestSnapshot:
        now = self.utcnow()
        model = InvoiceSignatureRequest(
            invoice_id=invoice_id,
            idempotency_key=idempotency_key,
            status=PENDING,
            provider_response=None,
            lock_owner=None,
            lock_token=None,
            lease_expires_at=None,
            locked_at=None,
            attempts=0,
            next_retry_at=None,
            last_error_code=None,
            last_error=None,
            completed_at=None,
            provider_reference=None,
            provider_request_state=PRS_NOT_SENT,
            provider_idempotency_key=provider_idempotency_key,
            dispatched_at=None,
            created_at=now,
            updated_at=now,
        )
        self.session.add(model)
        try:
            await self.session.commit()
            await self.session.refresh(model)
            return self._snapshot(model)
        except IntegrityError:
            await self.session.rollback()
            existing = await self.get_by_invoice_id(invoice_id)
            if existing is None:
                raise
            return existing

    async def claim_for_processing(
        self,
        *,
        invoice_id: int,
        lock_owner: str,
        lock_token: str,
        lease_ttl_seconds: int,
        max_attempts: int,
        now: datetime | None = None,
    ) -> bool:
        now = now or self.utcnow()
        lease_expires_at = now + timedelta(seconds=lease_ttl_seconds)
        stmt = (
            update(InvoiceSignatureRequest)
            .where(InvoiceSignatureRequest.invoice_id == invoice_id)
            .where(InvoiceSignatureRequest.provider_request_state == PRS_NOT_SENT)
            .where(InvoiceSignatureRequest.attempts < max_attempts)
            .where(
                and_(
                    (InvoiceSignatureRequest.next_retry_at.is_(None)) | (InvoiceSignatureRequest.next_retry_at <= now)
                )
            )
            .where(
                and_(
                    InvoiceSignatureRequest.status.in_([PENDING, FAILED, CONTINGENCY])
                    | and_(
                        InvoiceSignatureRequest.status == PROCESSING,
                        InvoiceSignatureRequest.lease_expires_at.is_not(None),
                        InvoiceSignatureRequest.lease_expires_at < now,
                    )
                )
            )
            .values(
                status=PROCESSING,
                lock_owner=lock_owner,
                lock_token=lock_token,
                lease_expires_at=lease_expires_at,
                locked_at=now,
                attempts=InvoiceSignatureRequest.attempts + 1,
                next_retry_at=None,
                last_error_code=None,
                last_error=None,
                provider_request_state=PRS_NOT_SENT,
                dispatched_at=None,
                updated_at=now,
            )
        )
        result = await self.session.execute(stmt)
        await self.session.commit()
        return (result.rowcount or 0) == 1

    async def renew_lease(self, *, invoice_id: int, lock_token: str, lease_ttl_seconds: int, now: datetime | None = None) -> bool:
        now = now or self.utcnow()
        lease_expires_at = now + timedelta(seconds=lease_ttl_seconds)
        stmt = (
            update(InvoiceSignatureRequest)
            .where(InvoiceSignatureRequest.invoice_id == invoice_id)
            .where(InvoiceSignatureRequest.lock_token == lock_token)
            .where(InvoiceSignatureRequest.status == PROCESSING)
            .where(InvoiceSignatureRequest.lease_expires_at.is_not(None))
            .where(InvoiceSignatureRequest.lease_expires_at > now)
            .values(lease_expires_at=lease_expires_at, updated_at=now)
        )
        result = await self.session.execute(stmt)
        await self.session.commit()
        return (result.rowcount or 0) == 1

    async def mark_dispatched(
        self,
        *,
        invoice_id: int,
        lock_token: str,
        provider_idempotency_key: str,
        now: datetime | None = None,
    ) -> bool:
        now = now or self.utcnow()
        stmt = (
            update(InvoiceSignatureRequest)
            .where(InvoiceSignatureRequest.invoice_id == invoice_id)
            .where(InvoiceSignatureRequest.lock_token == lock_token)
            .where(InvoiceSignatureRequest.status == PROCESSING)
            .where(InvoiceSignatureRequest.lease_expires_at.is_not(None))
            .where(InvoiceSignatureRequest.lease_expires_at > now)
            .where(InvoiceSignatureRequest.provider_request_state == PRS_NOT_SENT)
            .values(
                provider_request_state=PRS_DISPATCHED,
                dispatched_at=now,
                provider_idempotency_key=provider_idempotency_key,
                updated_at=now,
            )
        )
        result = await self.session.execute(stmt)
        await self.session.commit()
        return (result.rowcount or 0) == 1

    async def mark_completed(
        self,
        *,
        invoice_id: int,
        lock_token: str,
        provider_response: dict[str, Any],
        provider_reference: str | None,
        now: datetime | None = None,
    ) -> bool:
        now = now or self.utcnow()
        stmt = (
            update(InvoiceSignatureRequest)
            .where(InvoiceSignatureRequest.invoice_id == invoice_id)
            .where(InvoiceSignatureRequest.lock_token == lock_token)
            .where(InvoiceSignatureRequest.status == PROCESSING)
            .where(InvoiceSignatureRequest.lease_expires_at.is_not(None))
            .where(InvoiceSignatureRequest.lease_expires_at > now)
            .values(
                status=COMPLETED,
                provider_response=provider_response,
                provider_reference=provider_reference,
                provider_request_state=PRS_CONFIRMED,
                completed_at=now,
                lease_expires_at=None,
                next_retry_at=None,
                last_error=None,
                last_error_code=None,
                updated_at=now,
            )
        )
        result = await self.session.execute(stmt)
        await self.session.commit()
        return (result.rowcount or 0) == 1

    async def mark_failure(
        self,
        *,
        invoice_id: int,
        lock_token: str,
        status: str,
        error_code: str,
        error_message: str,
        next_retry_at: datetime | None,
        provider_request_state: str,
        now: datetime | None = None,
    ) -> bool:
        now = now or self.utcnow()
        stmt = (
            update(InvoiceSignatureRequest)
            .where(InvoiceSignatureRequest.invoice_id == invoice_id)
            .where(InvoiceSignatureRequest.lock_token == lock_token)
            .where(InvoiceSignatureRequest.status == PROCESSING)
            .where(InvoiceSignatureRequest.lease_expires_at.is_not(None))
            .where(InvoiceSignatureRequest.lease_expires_at > now)
            .values(
                status=status,
                provider_request_state=provider_request_state,
                last_error_code=error_code,
                last_error=error_message[:4000],
                next_retry_at=next_retry_at,
                lease_expires_at=None,
                updated_at=now,
            )
        )
        result = await self.session.execute(stmt)
        await self.session.commit()
        return (result.rowcount or 0) == 1

    async def mark_reconciliation_required_if_uncertain(self, *, invoice_id: int, now: datetime | None = None) -> bool:
        now = now or self.utcnow()
        stmt = (
            update(InvoiceSignatureRequest)
            .where(InvoiceSignatureRequest.invoice_id == invoice_id)
            .where(InvoiceSignatureRequest.status == PROCESSING)
            .where(InvoiceSignatureRequest.lease_expires_at.is_not(None))
            .where(InvoiceSignatureRequest.lease_expires_at < now)
            .where(InvoiceSignatureRequest.provider_request_state.in_(list(UNCERTAIN_PRS)))
            .values(
                status=RECONCILIATION_REQUIRED,
                lock_owner=None,
                lock_token=None,
                lease_expires_at=None,
                next_retry_at=None,
                last_error_code=InvoiceSignatureRequest.last_error_code,
                updated_at=now,
            )
        )
        result = await self.session.execute(stmt)
        await self.session.commit()
        return (result.rowcount or 0) == 1

    async def create_attempt(
        self,
        *,
        request_id: int,
        invoice_id: int,
        attempt_no: int,
        lock_owner: str | None,
        lock_token: str | None,
        provider_idempotency_key: str | None,
        provider_request_state_before: str | None,
        provider_request_state_after: str | None,
        result_state: str,
        error_code: str | None = None,
        error_message: str | None = None,
        provider_reference: str | None = None,
        provider_response_snapshot: dict[str, Any] | None = None,
        started_at: datetime | None = None,
        dispatched_at: datetime | None = None,
        finished_at: datetime | None = None,
        lease_expires_at: datetime | None = None,
    ) -> None:
        attempt = InvoiceSignatureAttempt(
            invoice_signature_request_id=request_id,
            invoice_id=invoice_id,
            attempt_no=attempt_no,
            lock_owner=lock_owner,
            lock_token=lock_token,
            provider_idempotency_key=provider_idempotency_key,
            provider_request_state_before=provider_request_state_before,
            provider_request_state_after=provider_request_state_after,
            result_state=result_state,
            error_code=error_code,
            error_message=error_message[:4000] if error_message else None,
            provider_reference=provider_reference,
            provider_response_snapshot=provider_response_snapshot,
            started_at=started_at,
            dispatched_at=dispatched_at,
            finished_at=finished_at,
            lease_expires_at=lease_expires_at,
            created_at=self.utcnow(),
            updated_at=self.utcnow(),
        )
        self.session.add(attempt)
        await self.session.commit()

    async def list_attempts(self, request_id: int) -> list[InvoiceSignatureAttempt]:
        rows = await self.session.execute(
            select(InvoiceSignatureAttempt)
            .where(InvoiceSignatureAttempt.invoice_signature_request_id == request_id)
            .order_by(InvoiceSignatureAttempt.attempt_no.asc())
        )
        return list(rows.scalars().all())

    @staticmethod
    def _snapshot(model: InvoiceSignatureRequest) -> SignatureRequestSnapshot:
        provider_response = dict(model.provider_response) if isinstance(model.provider_response, dict) else model.provider_response
        return SignatureRequestSnapshot(
            id=model.id,
            invoice_id=model.invoice_id,
            idempotency_key=model.idempotency_key,
            status=model.status,
            provider_response=provider_response,
            lock_owner=model.lock_owner,
            lock_token=model.lock_token,
            lease_expires_at=model.lease_expires_at,
            locked_at=model.locked_at,
            attempts=int(model.attempts or 0),
            next_retry_at=model.next_retry_at,
            last_error_code=model.last_error_code,
            last_error=model.last_error,
            completed_at=model.completed_at,
            provider_reference=model.provider_reference,
            provider_request_state=model.provider_request_state or PRS_NOT_SENT,
            provider_idempotency_key=model.provider_idempotency_key,
            dispatched_at=model.dispatched_at,
        )
