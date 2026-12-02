from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.db.models import Invoice
from app.db.repositories.signature_requests import (
    COMPLETED,
    CONTINGENCY,
    FAILED,
    FAILED_TERMINAL,
    PENDING,
    PROCESSING,
    PRS_CONFIRMED,
    PRS_DISPATCHED,
    PRS_NOT_SENT,
    PRS_UNKNOWN,
    RECONCILIATION_REQUIRED,
    UNCERTAIN_PRS,
    SignatureRequestRepository,
    SignatureRequestSnapshot,
)
from app.services.provider_simulator import (
    ProviderCorruptResponseError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    SigningProviderSimulator,
)

logger = logging.getLogger(__name__)


class InvoiceNotFoundError(Exception):
    pass


class SignatureProviderError(Exception):
    def __init__(self, message: str, *, status_code: int, error_code: str):
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code


class SignatureInProgressError(Exception):
    def __init__(self, invoice_id: int, idempotency_key: str, status: str):
        super().__init__("Signature request in progress")
        self.invoice_id = invoice_id
        self.idempotency_key = idempotency_key
        self.status = status


class IdempotencyKeyMismatchError(Exception):
    def __init__(self, invoice_id: int, stored_key: str, received_key: str):
        super().__init__("Idempotency key mismatch for invoice")
        self.invoice_id = invoice_id
        self.stored_key = stored_key
        self.received_key = received_key


@dataclass
class SignResult:
    invoice_id: int
    idempotency_key: str
    status: str
    request_status: str
    provider_request_state: str
    signature: str | None
    provider: str
    provider_reference: str | None
    signed_at: str | None
    reused: bool
    attempts: int
    next_retry_at: datetime | None = None
    last_error_code: str | None = None
    last_error: str | None = None
    lease_expires_at: datetime | None = None
    completed_at: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "invoice_id": self.invoice_id,
            "idempotency_key": self.idempotency_key,
            "status": self.status,
            "request_status": self.request_status,
            "provider_request_state": self.provider_request_state,
            "signature": self.signature,
            "provider": self.provider,
            "provider_reference": self.provider_reference,
            "signed_at": self.signed_at,
            "reused": self.reused,
            "attempts": self.attempts,
            "next_retry_at": self.next_retry_at.isoformat() if self.next_retry_at else None,
            "last_error_code": self.last_error_code,
            "last_error": self.last_error,
            "lease_expires_at": self.lease_expires_at.isoformat() if self.lease_expires_at else None,
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
        }


class SigningService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], provider: SigningProviderSimulator | None = None):
        self._session_factory = session_factory
        self._provider = provider or SigningProviderSimulator(
            min_latency_ms=settings.provider_min_latency_ms,
            max_latency_ms=settings.provider_max_latency_ms,
            fail_503_rate=settings.provider_503_rate,
            corrupt_rate=settings.provider_corrupt_rate,
            max_requests_per_second=settings.provider_max_concurrent_per_second,
        )
        self._inflight: dict[int, asyncio.Future[SignResult]] = {}
        self._inflight_lock: asyncio.Lock | None = None
        self._inflight_lock_loop: asyncio.AbstractEventLoop | None = None

    async def _get_inflight_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._inflight_lock is None or self._inflight_lock_loop is not loop:
            self._inflight_lock = asyncio.Lock()
            self._inflight_lock_loop = loop
            self._inflight = {}
        return self._inflight_lock

    async def get_status(self, invoice_id: int) -> SignResult | None:
        async with self._session_factory() as session:
            repo = SignatureRequestRepository(session)
            snap = await repo.get_by_invoice_id(invoice_id)
            if snap is None:
                return None
            return self._snapshot_to_result(snap, reused=True)

    async def sign_invoice(self, invoice_id: int, idempotency_key: str | None) -> SignResult:
        lock = await self._get_inflight_lock()
        async with lock:
            existing = self._inflight.get(invoice_id)
            if existing is not None:
                result = await existing
                return self._reuse_result(result)

            loop = asyncio.get_running_loop()
            future: asyncio.Future[SignResult] = loop.create_future()
            future.add_done_callback(lambda f: f.exception() if f.done() and not f.cancelled() else None)
            self._inflight[invoice_id] = future

        try:
            result = await self._sign_invoice_once(invoice_id, idempotency_key)
            if not future.done():
                future.set_result(result)
            return result
        except Exception as exc:
            if not future.done():
                future.set_exception(exc)
            raise
        finally:
            lock = await self._get_inflight_lock()
            async with lock:
                if self._inflight.get(invoice_id) is future:
                    self._inflight.pop(invoice_id, None)

    async def _sign_invoice_once(self, invoice_id: int, idempotency_key: str | None) -> SignResult:
        async with self._session_factory() as session:
            await self._ensure_invoice_exists(session, invoice_id)
            repo = SignatureRequestRepository(session)
            snap = await repo.get_by_invoice_id(invoice_id)
            if snap is None:
                key = idempotency_key or str(uuid4())
                snap = await repo.create_pending(invoice_id, key, key)
            self._assert_idempotency_key(snap, idempotency_key)
            if snap.status == COMPLETED:
                return self._snapshot_to_result(snap, reused=True)

        deadline = asyncio.get_running_loop().time() + settings.signing_processing_wait_seconds
        while asyncio.get_running_loop().time() < deadline:
            async with self._session_factory() as session:
                repo = SignatureRequestRepository(session)
                snap = await repo.get_by_invoice_id(invoice_id)
                if snap is None:
                    raise InvoiceNotFoundError(f"Invoice {invoice_id} not found")
                self._assert_idempotency_key(snap, idempotency_key)
                await self._recover_stale_uncertain_if_needed(repo, snap)
                snap = await repo.get_by_invoice_id(invoice_id)
                assert snap is not None

                if snap.status == COMPLETED:
                    return self._snapshot_to_result(snap, reused=True)

                if snap.status in {RECONCILIATION_REQUIRED, CONTINGENCY, FAILED_TERMINAL}:
                    raise SignatureInProgressError(invoice_id, snap.idempotency_key, snap.status)

                if snap.status == FAILED and not self._is_claimable_failed(snap):
                    raise SignatureInProgressError(invoice_id, snap.idempotency_key, snap.status)

                if self._can_claim(snap):
                    lock_owner = f"svc-{uuid4()}"
                    lock_token = str(uuid4())
                    claimed = await repo.claim_for_processing(
                        invoice_id=invoice_id,
                        lock_owner=lock_owner,
                        lock_token=lock_token,
                        lease_ttl_seconds=settings.signing_lease_ttl_seconds,
                        max_attempts=settings.signing_max_attempts,
                    )
                    if claimed:
                        claimed_snap = await repo.get_by_invoice_id(invoice_id)
                        assert claimed_snap is not None
                        try:
                            return await self._execute_claimed(claimed_snap, lock_owner, lock_token)
                        except SignatureProviderError:
                            raise
                        except SignatureInProgressError:
                            raise
                        except Exception as exc:
                            await self._handle_unexpected_claim_failure(claimed_snap, lock_owner, lock_token, exc)
                            raise

            await asyncio.sleep(settings.signing_processing_poll_ms / 1000)

        async with self._session_factory() as session:
            repo = SignatureRequestRepository(session)
            snap = await repo.get_by_invoice_id(invoice_id)
            if snap and snap.status == COMPLETED:
                return self._snapshot_to_result(snap, reused=True)
            if snap is None:
                raise InvoiceNotFoundError(f"Invoice {invoice_id} not found")
            raise SignatureInProgressError(invoice_id, snap.idempotency_key, snap.status)

    def _is_claimable_failed(self, snap: SignatureRequestSnapshot) -> bool:
        now = self._utcnow()
        return (
            snap.status == FAILED
            and snap.provider_request_state == PRS_NOT_SENT
            and snap.attempts < settings.signing_max_attempts
            and (snap.next_retry_at is None or snap.next_retry_at <= now)
        )

    def _can_claim(self, snap: SignatureRequestSnapshot) -> bool:
        now = self._utcnow()
        if snap.provider_request_state != PRS_NOT_SENT:
            return False
        if snap.attempts >= settings.signing_max_attempts:
            return False
        if snap.next_retry_at is not None and snap.next_retry_at > now:
            return False
        if snap.status in {PENDING, FAILED, CONTINGENCY}:
            return True
        if snap.status == PROCESSING and snap.lease_expires_at is not None and snap.lease_expires_at < now:
            return True
        return False

    async def _recover_stale_uncertain_if_needed(self, repo: SignatureRequestRepository, snap: SignatureRequestSnapshot) -> None:
        now = self._utcnow()
        if (
            snap.status == PROCESSING
            and snap.lease_expires_at is not None
            and snap.lease_expires_at < now
            and snap.provider_request_state in UNCERTAIN_PRS
        ):
            await repo.mark_reconciliation_required_if_uncertain(invoice_id=snap.invoice_id, now=now)

    async def _execute_claimed(self, snap: SignatureRequestSnapshot, lock_owner: str, lock_token: str) -> SignResult:
        started_at = self._utcnow()
        attempt_no = snap.attempts
        provider_key = snap.provider_idempotency_key or snap.idempotency_key

        async with self._session_factory() as session:
            repo = SignatureRequestRepository(session)
            dispatched = await repo.mark_dispatched(
                invoice_id=snap.invoice_id,
                lock_token=lock_token,
                provider_idempotency_key=provider_key,
            )
        if not dispatched:
            return await self._load_or_in_progress(snap.invoice_id)

        dispatched_at = self._utcnow()
        try:
            provider_result = await self._provider.sign(snap.invoice_id, provider_key)
        except ProviderRateLimitError as exc:
            await self._handle_failure(snap, attempt_no, lock_owner, lock_token, provider_key, "rate_limited", str(exc), started_at, dispatched_at)
            raise SignatureProviderError(str(exc), status_code=429, error_code="provider_rate_limited") from exc
        except ProviderUnavailableError as exc:
            await self._handle_failure(snap, attempt_no, lock_owner, lock_token, provider_key, "provider_unavailable", str(exc), started_at, dispatched_at)
            raise SignatureProviderError(str(exc), status_code=503, error_code="provider_unavailable") from exc
        except (ProviderTimeoutError, ProviderCorruptResponseError) as exc:
            code = "provider_timeout" if isinstance(exc, ProviderTimeoutError) else "provider_corrupt_response"
            await self._handle_failure(snap, attempt_no, lock_owner, lock_token, provider_key, code, str(exc), started_at, dispatched_at)
            raise SignatureProviderError(str(exc), status_code=502, error_code=code) from exc
        except Exception as exc:
            logger.exception("Unexpected signing error", extra={"invoice_id": snap.invoice_id})
            await self._handle_failure(snap, attempt_no, lock_owner, lock_token, provider_key, "unexpected", str(exc), started_at, dispatched_at)
            raise

        response = {
            "signature": provider_result.signature,
            "provider": "simulated",
            "provider_reference": provider_result.provider_reference,
            "signed_at": provider_result.signed_at,
            "status": "signed",
        }
        async with self._session_factory() as session:
            repo = SignatureRequestRepository(session)
            ok = await repo.mark_completed(
                invoice_id=snap.invoice_id,
                lock_token=lock_token,
                provider_response=response,
                provider_reference=provider_result.provider_reference,
            )
            finished_at = self._utcnow()
            if ok:
                await repo.create_attempt(
                    request_id=snap.id,
                    invoice_id=snap.invoice_id,
                    attempt_no=attempt_no,
                    lock_owner=lock_owner,
                    lock_token=lock_token,
                    provider_idempotency_key=provider_key,
                    provider_request_state_before=PRS_DISPATCHED,
                    provider_request_state_after=PRS_CONFIRMED,
                    result_state=COMPLETED,
                    provider_reference=provider_result.provider_reference,
                    provider_response_snapshot={"signature": provider_result.signature, "provider_reference": provider_result.provider_reference},
                    started_at=started_at,
                    dispatched_at=dispatched_at,
                    finished_at=finished_at,
                    lease_expires_at=snap.lease_expires_at,
                )
        if not ok:
            return await self._load_or_in_progress(snap.invoice_id)

        async with self._session_factory() as session:
            repo = SignatureRequestRepository(session)
            final = await repo.get_by_invoice_id(snap.invoice_id)
            assert final is not None
            return self._snapshot_to_result(final, reused=False)

    async def _handle_failure(
        self,
        snap: SignatureRequestSnapshot,
        attempt_no: int,
        lock_owner: str,
        lock_token: str,
        provider_key: str,
        error_code: str,
        message: str,
        started_at: datetime,
        dispatched_at: datetime,
    ) -> None:
        # Conservative: after dispatch we cannot prove no external effect.
        target_status = RECONCILIATION_REQUIRED
        target_prs = PRS_UNKNOWN
        next_retry_at = None
        if snap.attempts >= settings.signing_max_attempts and error_code in {"provider_unavailable", "rate_limited"}:
            target_status = CONTINGENCY

        async with self._session_factory() as session:
            repo = SignatureRequestRepository(session)
            ok = await repo.mark_failure(
                invoice_id=snap.invoice_id,
                lock_token=lock_token,
                status=target_status,
                error_code=error_code,
                error_message=message,
                next_retry_at=next_retry_at,
                provider_request_state=target_prs,
            )
            if ok:
                await repo.create_attempt(
                    request_id=snap.id,
                    invoice_id=snap.invoice_id,
                    attempt_no=attempt_no,
                    lock_owner=lock_owner,
                    lock_token=lock_token,
                    provider_idempotency_key=provider_key,
                    provider_request_state_before=PRS_DISPATCHED,
                    provider_request_state_after=target_prs,
                    result_state=target_status,
                    error_code=error_code,
                    error_message=message,
                    started_at=started_at,
                    dispatched_at=dispatched_at,
                    finished_at=self._utcnow(),
                    lease_expires_at=snap.lease_expires_at,
                )

    async def _handle_unexpected_claim_failure(
        self, snap: SignatureRequestSnapshot, lock_owner: str, lock_token: str, exc: Exception
    ) -> None:
        async with self._session_factory() as session:
            repo = SignatureRequestRepository(session)
            current = await repo.get_by_invoice_id(snap.invoice_id)
            if current is None:
                return
            # If dispatch was not persisted, this is pre-dispatch; safe to fail as not_sent.
            if current.status == PROCESSING and current.lock_token == lock_token and current.provider_request_state == PRS_NOT_SENT:
                await repo.mark_failure(
                    invoice_id=snap.invoice_id,
                    lock_token=lock_token,
                    status=FAILED,
                    error_code="unexpected_pre_dispatch",
                    error_message=str(exc),
                    next_retry_at=None,
                    provider_request_state=PRS_NOT_SENT,
                )

    async def _load_or_in_progress(self, invoice_id: int) -> SignResult:
        async with self._session_factory() as session:
            repo = SignatureRequestRepository(session)
            snap = await repo.get_by_invoice_id(invoice_id)
            if snap is None:
                raise InvoiceNotFoundError(f"Invoice {invoice_id} not found")
            if snap.status == COMPLETED:
                return self._snapshot_to_result(snap, reused=True)
            raise SignatureInProgressError(invoice_id, snap.idempotency_key, snap.status)

    async def _ensure_invoice_exists(self, session: AsyncSession, invoice_id: int) -> None:
        result = await session.execute(select(Invoice.id).where(Invoice.id == invoice_id))
        if result.scalar_one_or_none() is None:
            raise InvoiceNotFoundError(f"Invoice {invoice_id} not found")

    @staticmethod
    def _assert_idempotency_key(snap: SignatureRequestSnapshot, received: str | None) -> None:
        if received and received != snap.idempotency_key:
            raise IdempotencyKeyMismatchError(snap.invoice_id, snap.idempotency_key, received)

    @staticmethod
    def _utcnow() -> datetime:
        return datetime.now(timezone.utc).replace(tzinfo=None)

    def _snapshot_to_result(self, snap: SignatureRequestSnapshot, reused: bool) -> SignResult:
        data = snap.provider_response or {}
        status = "signed" if snap.status == COMPLETED else snap.status
        return SignResult(
            invoice_id=snap.invoice_id,
            idempotency_key=snap.idempotency_key,
            status=status,
            request_status=snap.status,
            provider_request_state=snap.provider_request_state,
            signature=data.get("signature") if isinstance(data, dict) else None,
            provider=str(data.get("provider", "simulated")) if isinstance(data, dict) else "simulated",
            provider_reference=snap.provider_reference or (data.get("provider_reference") if isinstance(data, dict) else None),
            signed_at=data.get("signed_at") if isinstance(data, dict) else None,
            reused=reused,
            attempts=snap.attempts,
            next_retry_at=snap.next_retry_at,
            last_error_code=snap.last_error_code,
            last_error=snap.last_error,
            lease_expires_at=snap.lease_expires_at,
            completed_at=snap.completed_at,
        )

    @staticmethod
    def _reuse_result(result: SignResult) -> SignResult:
        return SignResult(
            invoice_id=result.invoice_id,
            idempotency_key=result.idempotency_key,
            status=result.status,
            request_status=result.request_status,
            provider_request_state=result.provider_request_state,
            signature=result.signature,
            provider=result.provider,
            provider_reference=result.provider_reference,
            signed_at=result.signed_at,
            reused=True,
            attempts=result.attempts,
            next_retry_at=result.next_retry_at,
            last_error_code=result.last_error_code,
            last_error=result.last_error,
            lease_expires_at=result.lease_expires_at,
            completed_at=result.completed_at,
        )
