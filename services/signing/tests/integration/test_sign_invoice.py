import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.services.provider_simulator import (
    ProviderCorruptResponseError,
    ProviderRateLimitError,
    ProviderResult,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.services.signing_service import SigningService


UTCNOW = lambda: datetime.now(timezone.utc).replace(tzinfo=None)


async def _create_invoice(db_session, invoice_number: str) -> int:
    now = UTCNOW()
    unique_number = f"{invoice_number}-{uuid.uuid4().hex[:12]}"
    await db_session.execute(
        text("""
            INSERT INTO invoices (invoice_number, status, attempts, created_at, updated_at)
            VALUES (:invoice_number, 'pending', 0, :now, :now)
        """),
        {"invoice_number": unique_number, "now": now},
    )
    await db_session.commit()
    result = await db_session.execute(text("SELECT id FROM invoices WHERE invoice_number = :n"), {"n": unique_number})
    return int(result.scalar_one())


async def _cleanup_invoice(db_session, invoice_id: int) -> None:
    await db_session.execute(text("DELETE FROM invoice_signature_attempts WHERE invoice_id = :id"), {"id": invoice_id})
    await db_session.execute(text("DELETE FROM invoice_signature_requests WHERE invoice_id = :id"), {"id": invoice_id})
    await db_session.execute(text("DELETE FROM invoices WHERE id = :id"), {"id": invoice_id})
    await db_session.commit()


async def _insert_request(db_session, *, invoice_id: int, idempotency_key: str, status: str, provider_request_state: str,
                          attempts: int = 0, lock_owner=None, lock_token=None, lease_expires_at=None,
                          next_retry_at=None, provider_idempotency_key=None, provider_response=None,
                          last_error_code=None, last_error=None):
    now = UTCNOW()
    await db_session.execute(text("""
        INSERT INTO invoice_signature_requests
        (invoice_id, idempotency_key, status, provider_response, lock_owner, lock_token, lease_expires_at,
         locked_at, attempts, next_retry_at, last_error_code, last_error, provider_reference, provider_request_state,
         provider_idempotency_key, dispatched_at, created_at, updated_at)
        VALUES (:invoice_id, :idempotency_key, :status, :provider_response, :lock_owner, :lock_token, :lease_expires_at,
                :locked_at, :attempts, :next_retry_at, :last_error_code, :last_error, NULL, :provider_request_state,
                :provider_idempotency_key, :dispatched_at, :now, :now)
    """), {
        "invoice_id": invoice_id,
        "idempotency_key": idempotency_key,
        "status": status,
        "provider_response": json.dumps(provider_response) if isinstance(provider_response, dict) else provider_response,
        "lock_owner": lock_owner,
        "lock_token": lock_token,
        "lease_expires_at": lease_expires_at,
        "locked_at": now if lock_token else None,
        "attempts": attempts,
        "next_retry_at": next_retry_at,
        "last_error_code": last_error_code,
        "last_error": last_error,
        "provider_request_state": provider_request_state,
        "provider_idempotency_key": provider_idempotency_key or idempotency_key,
        "dispatched_at": now if provider_request_state in ("dispatched", "provider_accepted", "response_received", "unknown", "confirmed") else None,
        "now": now,
    })
    await db_session.commit()
    row = await db_session.execute(text("SELECT id FROM invoice_signature_requests WHERE invoice_id=:id"), {"id": invoice_id})
    return int(row.scalar_one())


@pytest.mark.asyncio
async def test_healthcheck(client):
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_sign_invoice_success(client, db_session, monkeypatch):
    invoice_id = await _create_invoice(db_session, "INV-SIGN-OK-001")
    try:
        async def ok_sign(self, invoice_id: int, idempotency_key: str):
            return ProviderResult(signature="sig-ok", provider_reference="ref-ok", signed_at="2026-12-02T00:00:00Z")

        monkeypatch.setattr("app.services.provider_simulator.SigningProviderSimulator.sign", ok_sign)
        response = await client.post("/api/v1/sign-invoice", json={"invoice_id": invoice_id, "idempotency_key": "11111111-1111-4111-8111-111111111111"})
        assert response.status_code == 200
        body = response.json()
        assert body["invoice_id"] == invoice_id
        assert body["status"] == "signed"
        assert body["request_status"] == "completed"
        assert body["provider_request_state"] == "confirmed"
        assert body["signature"] == "sig-ok"
        assert body["reused"] is False
    finally:
        await _cleanup_invoice(db_session, invoice_id)


@pytest.mark.asyncio
async def test_duplicate_request_reuses_persisted_result(client, db_session, monkeypatch):
    invoice_id = await _create_invoice(db_session, "INV-SIGN-DUP-001")
    calls = {"count": 0}

    async def ok_sign(self, invoice_id: int, idempotency_key: str):
        calls["count"] += 1
        return ProviderResult(signature="sig-dup", provider_reference="ref-dup", signed_at="2026-12-02T00:00:00Z")

    monkeypatch.setattr("app.services.provider_simulator.SigningProviderSimulator.sign", ok_sign)
    try:
        payload = {"invoice_id": invoice_id, "idempotency_key": "22222222-2222-4222-8222-222222222222"}
        r1 = await client.post("/api/v1/sign-invoice", json=payload)
        r2 = await client.post("/api/v1/sign-invoice", json=payload)
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r1.json()["signature"] == r2.json()["signature"]
        assert r2.json()["reused"] is True
        assert calls["count"] == 1
    finally:
        await _cleanup_invoice(db_session, invoice_id)


@pytest.mark.asyncio
async def test_idempotency_key_mismatch_returns_409(client, db_session, monkeypatch):
    invoice_id = await _create_invoice(db_session, "INV-SIGN-MISMATCH-001")
    try:
        async def ok_sign(self, invoice_id: int, idempotency_key: str):
            return ProviderResult(signature="sig-mm", provider_reference="ref-mm", signed_at="2026-12-02T00:00:00Z")

        monkeypatch.setattr("app.services.provider_simulator.SigningProviderSimulator.sign", ok_sign)
        r1 = await client.post("/api/v1/sign-invoice", json={"invoice_id": invoice_id, "idempotency_key": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"})
        assert r1.status_code == 200
        r2 = await client.post("/api/v1/sign-invoice", json={"invoice_id": invoice_id, "idempotency_key": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"})
        assert r2.status_code == 409
        detail = r2.json()["detail"]
        assert detail["error_code"] == "idempotency_key_mismatch"
        assert detail["stored_idempotency_key"] == "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        assert detail["received_idempotency_key"] == "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    finally:
        await _cleanup_invoice(db_session, invoice_id)


@pytest.mark.asyncio
async def test_five_concurrent_requests_same_invoice_single_operation(client, db_session, monkeypatch):
    invoice_id = await _create_invoice(db_session, "INV-SIGN-CONC-001")
    calls = {"count": 0}

    async def slow_sign(self, invoice_id: int, idempotency_key: str):
        calls["count"] += 1
        await asyncio.sleep(0.2)
        return ProviderResult(signature="sig-conc", provider_reference="ref-conc", signed_at="2026-12-02T00:00:00Z")

    monkeypatch.setattr("app.services.provider_simulator.SigningProviderSimulator.sign", slow_sign)
    try:
        payload = {"invoice_id": invoice_id, "idempotency_key": "33333333-3333-4333-8333-333333333333"}
        responses = await asyncio.gather(*[client.post("/api/v1/sign-invoice", json=payload) for _ in range(5)])
        assert all(r.status_code == 200 for r in responses)
        bodies = [r.json() for r in responses]
        assert {b["signature"] for b in bodies} == {"sig-conc"}
        assert all(b["request_status"] == "completed" for b in bodies)
        assert calls["count"] == 1
        await db_session.rollback()
        row = await db_session.execute(text("SELECT COUNT(*) FROM invoice_signature_requests WHERE invoice_id = :id"), {"id": invoice_id})
        assert int(row.scalar_one()) == 1
        attempts = await db_session.execute(text("SELECT COUNT(*) FROM invoice_signature_attempts WHERE invoice_id = :id"), {"id": invoice_id})
        assert int(attempts.scalar_one()) == 1
    finally:
        await _cleanup_invoice(db_session, invoice_id)


@pytest.mark.asyncio
async def test_two_independent_operations_same_invoice(db_session, monkeypatch):
    from app.db.session import SessionLocal

    invoice_id = await _create_invoice(db_session, "INV-SIGN-INDEP-001")
    calls = {"count": 0}

    async def slow_sign(self, invoice_id: int, idempotency_key: str):
        calls["count"] += 1
        await asyncio.sleep(0.2)
        return ProviderResult(signature="sig-indep", provider_reference="ref-indep", signed_at="2026-12-02T00:00:00Z")

    monkeypatch.setattr("app.services.provider_simulator.SigningProviderSimulator.sign", slow_sign)

    service1 = SigningService(SessionLocal)
    service2 = SigningService(SessionLocal)
    try:
        r1, r2 = await asyncio.gather(
            service1.sign_invoice(invoice_id, "44444444-4444-4444-8444-444444444444"),
            service2.sign_invoice(invoice_id, "44444444-4444-4444-8444-444444444444"),
        )
        assert r1.signature == "sig-indep"
        assert r2.signature == "sig-indep"
        assert r1.request_status == "completed"
        assert r2.request_status == "completed"
        assert calls["count"] >= 1
        await db_session.rollback()
        row = await db_session.execute(text("SELECT COUNT(*) FROM invoice_signature_requests WHERE invoice_id = :id"), {"id": invoice_id})
        assert int(row.scalar_one()) == 1
        persisted = await db_session.execute(text("SELECT status, provider_request_state, provider_response FROM invoice_signature_requests WHERE invoice_id = :id"), {"id": invoice_id})
        status_value, prs, provider_response = persisted.one()
        if isinstance(provider_response, str):
            provider_response = json.loads(provider_response)
        assert status_value == "completed"
        assert prs == "confirmed"
        assert provider_response["signature"] == "sig-indep"
    finally:
        await _cleanup_invoice(db_session, invoice_id)


@pytest.mark.asyncio
async def test_get_status_endpoint_no_side_effects(client, db_session):
    invoice_id = await _create_invoice(db_session, "INV-SIGN-GET-001")
    try:
        r404 = await client.get(f"/api/v1/sign-invoice/{invoice_id}")
        assert r404.status_code == 404

        req_id = await _insert_request(db_session, invoice_id=invoice_id, idempotency_key="55555555-5555-4555-8555-555555555555", status="processing", provider_request_state="dispatched", attempts=1, lock_owner="w", lock_token="55555555-5555-4555-8555-555555555551", lease_expires_at=UTCNOW() + timedelta(seconds=30))
        r = await client.get(f"/api/v1/sign-invoice/{invoice_id}")
        assert r.status_code == 200
        body = r.json()
        assert body["request_status"] == "processing"
        assert body["provider_request_state"] == "dispatched"
        await db_session.rollback()
        count = await db_session.execute(text("SELECT attempts, status, provider_request_state FROM invoice_signature_requests WHERE id=:id"), {"id": req_id})
        attempts, status, prs = count.one()
        assert int(attempts) == 1
        assert status == "processing"
        assert prs == "dispatched"
    finally:
        await _cleanup_invoice(db_session, invoice_id)


@pytest.mark.asyncio
async def test_claim_competition_only_one_claims(db_session):
    from app.db.repositories.signature_requests import SignatureRequestRepository
    from app.db.session import SessionLocal

    invoice_id = await _create_invoice(db_session, "INV-SIGN-CLAIM-001")
    try:
        await _insert_request(db_session, invoice_id=invoice_id, idempotency_key="66666666-6666-4666-8666-666666666666", status="pending", provider_request_state="not_sent")

        async def claim(owner):
            async with SessionLocal() as s:
                repo = SignatureRequestRepository(s)
                return await repo.claim_for_processing(invoice_id=invoice_id, lock_owner=owner, lock_token=str(__import__("uuid").uuid4()), lease_ttl_seconds=30, max_attempts=5)

        r1, r2 = await asyncio.gather(claim("w1"), claim("w2"))
        assert sorted([r1, r2]) == [False, True]
        await db_session.rollback()
        row = await db_session.execute(text("SELECT status, attempts, provider_request_state, lock_token FROM invoice_signature_requests WHERE invoice_id=:id"), {"id": invoice_id})
        status, attempts, prs, lock_token = row.one()
        assert status == "processing"
        assert int(attempts) == 1
        assert prs == "not_sent"
        assert lock_token is not None
    finally:
        await _cleanup_invoice(db_session, invoice_id)


@pytest.mark.asyncio
async def test_lease_expired_not_sent_can_reclaim(db_session):
    from app.db.repositories.signature_requests import SignatureRequestRepository
    from app.db.session import SessionLocal

    invoice_id = await _create_invoice(db_session, "INV-SIGN-RECLAIM-001")
    try:
        await _insert_request(db_session, invoice_id=invoice_id, idempotency_key="77777777-7777-4777-8777-777777777777", status="processing", provider_request_state="not_sent", attempts=1, lock_owner="old", lock_token="77777777-7777-4777-8777-777777777771", lease_expires_at=UTCNOW() - timedelta(seconds=5))
        async with SessionLocal() as s:
            repo = SignatureRequestRepository(s)
            ok = await repo.claim_for_processing(invoice_id=invoice_id, lock_owner="new", lock_token="77777777-7777-4777-8777-777777777772", lease_ttl_seconds=30, max_attempts=5)
        assert ok is True
        await db_session.rollback()
        row = await db_session.execute(text("SELECT attempts, lock_token, status FROM invoice_signature_requests WHERE invoice_id=:id"), {"id": invoice_id})
        attempts, lock_token, status = row.one()
        assert int(attempts) == 2
        assert lock_token == "77777777-7777-4777-8777-777777777772"
        assert status == "processing"
    finally:
        await _cleanup_invoice(db_session, invoice_id)


@pytest.mark.asyncio
async def test_lease_expired_dispatched_goes_reconciliation_no_dispatch(db_session, monkeypatch):
    from app.db.session import SessionLocal

    invoice_id = await _create_invoice(db_session, "INV-SIGN-RECON-001")
    calls = {"count": 0}

    async def should_not_call(self, invoice_id: int, idempotency_key: str):
        calls["count"] += 1
        return ProviderResult(signature="bad", provider_reference="bad", signed_at="2026-12-02T00:00:00Z")

    monkeypatch.setattr("app.services.provider_simulator.SigningProviderSimulator.sign", should_not_call)
    try:
        await _insert_request(db_session, invoice_id=invoice_id, idempotency_key="88888888-8888-4888-8888-888888888888", status="processing", provider_request_state="dispatched", attempts=1, lock_owner="old", lock_token="88888888-8888-4888-8888-888888888881", lease_expires_at=UTCNOW() - timedelta(seconds=5))
        service = SigningService(SessionLocal)
        # GET must not initiate dispatch/signature; may expose stale processing before recovery.
        result = await service.get_status(invoice_id)
        assert result is not None
        assert result.request_status in ("processing", "reconciliation_required")
        assert calls["count"] == 0

        from app.services.signing_service import SignatureInProgressError
        with pytest.raises(SignatureInProgressError) as exc:
            await service.sign_invoice(invoice_id, "88888888-8888-4888-8888-888888888888")
        assert exc.value.status == "reconciliation_required"
        assert calls["count"] == 0
        await db_session.rollback()
        row = await db_session.execute(text("SELECT status, provider_request_state FROM invoice_signature_requests WHERE invoice_id=:id"), {"id": invoice_id})
        status, prs = row.one()
        assert status == "reconciliation_required"
        assert prs in ("dispatched", "unknown")
    finally:
        await _cleanup_invoice(db_session, invoice_id)


@pytest.mark.asyncio
async def test_fencing_old_token_cannot_write(db_session):
    from app.db.repositories.signature_requests import SignatureRequestRepository
    from app.db.session import SessionLocal

    invoice_id = await _create_invoice(db_session, "INV-SIGN-FENCE-001")
    try:
        await _insert_request(db_session, invoice_id=invoice_id, idempotency_key="99999999-9999-4999-8999-999999999999", status="processing", provider_request_state="dispatched", attempts=1, lock_owner="new", lock_token="99999999-9999-4999-8999-999999999992", lease_expires_at=UTCNOW() + timedelta(seconds=30))
        async with SessionLocal() as s:
            repo = SignatureRequestRepository(s)
            ok = await repo.mark_completed(invoice_id=invoice_id, lock_token="old-token", provider_response={"signature": "x"}, provider_reference="ref")
        assert ok is False
        await db_session.rollback()
        row = await db_session.execute(text("SELECT status, provider_response FROM invoice_signature_requests WHERE invoice_id=:id"), {"id": invoice_id})
        status, pr = row.one()
        assert status == "processing"
        assert pr is None
    finally:
        await _cleanup_invoice(db_session, invoice_id)


@pytest.mark.asyncio
async def test_renew_after_expiration_rejected(db_session):
    from app.db.repositories.signature_requests import SignatureRequestRepository
    from app.db.session import SessionLocal

    invoice_id = await _create_invoice(db_session, "INV-SIGN-RENEW-001")
    try:
        token = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaab"
        await _insert_request(db_session, invoice_id=invoice_id, idempotency_key="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaac", status="processing", provider_request_state="not_sent", attempts=1, lock_owner="w", lock_token=token, lease_expires_at=UTCNOW() - timedelta(seconds=1))
        async with SessionLocal() as s:
            repo = SignatureRequestRepository(s)
            ok = await repo.renew_lease(invoice_id=invoice_id, lock_token=token, lease_ttl_seconds=30)
        assert ok is False
    finally:
        await _cleanup_invoice(db_session, invoice_id)


@pytest.mark.asyncio
async def test_final_write_after_expiration_rejected(db_session):
    from app.db.repositories.signature_requests import SignatureRequestRepository
    from app.db.session import SessionLocal

    invoice_id = await _create_invoice(db_session, "INV-SIGN-EXPIRE-WRITE-001")
    try:
        token = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbc"
        await _insert_request(db_session, invoice_id=invoice_id, idempotency_key="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbd", status="processing", provider_request_state="dispatched", attempts=1, lock_owner="w", lock_token=token, lease_expires_at=UTCNOW() - timedelta(seconds=1))
        async with SessionLocal() as s:
            repo = SignatureRequestRepository(s)
            ok = await repo.mark_completed(invoice_id=invoice_id, lock_token=token, provider_response={"signature": "x"}, provider_reference="ref")
        assert ok is False
        await db_session.rollback()
        row = await db_session.execute(text("SELECT status FROM invoice_signature_requests WHERE invoice_id=:id"), {"id": invoice_id})
        assert row.scalar_one() == "processing"
    finally:
        await _cleanup_invoice(db_session, invoice_id)


@pytest.mark.asyncio
async def test_get_all_states_no_side_effects(client, db_session):
    cases = [
        ("pending", "not_sent"),
        ("processing", "dispatched"),
        ("completed", "confirmed"),
        ("failed", "not_sent"),
        ("contingency", "unknown"),
        ("reconciliation_required", "unknown"),
        ("failed_terminal", "not_sent"),
    ]
    created = []
    try:
        for idx, (status, prs) in enumerate(cases, start=1):
            invoice_id = await _create_invoice(db_session, f"INV-SIGN-STATE-{idx:03d}")
            await _insert_request(db_session, invoice_id=invoice_id, idempotency_key=f"cccccccc-cccc-4ccc-8ccc-{idx:012d}", status=status, provider_request_state=prs, attempts=1, lock_owner="w" if status == "processing" else None, lock_token=f"cccccccc-cccc-4ccc-8ccc-{idx:012x}" if status == "processing" else None, lease_expires_at=UTCNOW() + timedelta(seconds=30) if status == "processing" else None, provider_response={"signature": "s", "status": "signed", "provider": "simulated"} if status == "completed" else None)
            created.append(invoice_id)
        for invoice_id, (status, prs) in zip(created, cases):
            r = await client.get(f"/api/v1/sign-invoice/{invoice_id}")
            assert r.status_code == 200
            body = r.json()
            assert body["request_status"] == status
            assert body["provider_request_state"] == prs
        await db_session.rollback()
        for invoice_id, (status, prs) in zip(created, cases):
            row = await db_session.execute(text("SELECT status, provider_request_state, attempts FROM invoice_signature_requests WHERE invoice_id=:id"), {"id": invoice_id})
            s, p, a = row.one()
            assert s == status
            assert p == prs
            assert int(a) == 1
    finally:
        for invoice_id in created:
            await _cleanup_invoice(db_session, invoice_id)


@pytest.mark.asyncio
async def test_crash_before_dispatch_marks_not_dispatched(db_session, monkeypatch):
    from app.db.session import SessionLocal
    from app.services.signing_service import SignatureProviderError

    invoice_id = await _create_invoice(db_session, "INV-SIGN-CRASH-PRE-001")
    original = SigningService._execute_claimed

    async def broken_execute(self, snap, lock_owner, lock_token):
        # Simulate crash before persisting dispatched by calling provider without dispatch? No: we directly mutate flow.
        # Instead, force mark_dispatched to fail by expiring lease is complex; easier: monkeypatch mark_dispatched to False.
        raise RuntimeError("boom before dispatch")

    monkeypatch.setattr(SigningService, "_execute_claimed", broken_execute)
    try:
        service = SigningService(SessionLocal)
        with pytest.raises(RuntimeError):
            await service.sign_invoice(invoice_id, "dddddddd-dddd-4ddd-8ddd-dddddddddddd")
        await db_session.rollback()
        row = await db_session.execute(text("SELECT status, provider_request_state, attempts FROM invoice_signature_requests WHERE invoice_id=:id"), {"id": invoice_id})
        status, prs, attempts = row.one()
        assert status == "failed"
        assert prs == "not_sent"
        assert int(attempts) >= 1
    finally:
        monkeypatch.setattr(SigningService, "_execute_claimed", original)
        await _cleanup_invoice(db_session, invoice_id)


@pytest.mark.asyncio
async def test_crash_after_dispatch_before_persist_completed_goes_reconciliation(db_session, monkeypatch):
    from app.db.session import SessionLocal
    from app.services.signing_service import SignatureInProgressError

    invoice_id = await _create_invoice(db_session, "INV-SIGN-CRASH-POST-001")

    async def ok_sign(self, invoice_id: int, idempotency_key: str):
        return ProviderResult(signature="sig-crash", provider_reference="ref-crash", signed_at="2026-12-02T00:00:00Z")

    monkeypatch.setattr("app.services.provider_simulator.SigningProviderSimulator.sign", ok_sign)

    from app.db.repositories.signature_requests import SignatureRequestRepository
    original_mark_completed = SignatureRequestRepository.mark_completed

    async def fail_mark_completed(self, **kwargs):
        return False

    monkeypatch.setattr(SignatureRequestRepository, "mark_completed", fail_mark_completed)
    try:
        service = SigningService(SessionLocal)
        with pytest.raises(SignatureInProgressError) as exc:
            await service.sign_invoice(invoice_id, "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee")
        assert exc.value.status in ("processing", "reconciliation_required", "contingency")
        await db_session.rollback()
        row = await db_session.execute(text("SELECT status, provider_request_state FROM invoice_signature_requests WHERE invoice_id=:id"), {"id": invoice_id})
        status, prs = row.one()
        assert status in ("processing", "reconciliation_required")
        assert prs in ("dispatched", "unknown")
    finally:
        monkeypatch.setattr(SignatureRequestRepository, "mark_completed", original_mark_completed)
        await _cleanup_invoice(db_session, invoice_id)


@pytest.mark.asyncio
async def test_attempt_history_no_duplicates(db_session, monkeypatch):
    from app.db.session import SessionLocal

    invoice_id = await _create_invoice(db_session, "INV-SIGN-HIST-001")

    async def ok_sign(self, invoice_id: int, idempotency_key: str):
        return ProviderResult(signature="sig-hist", provider_reference="ref-hist", signed_at="2026-12-02T00:00:00Z")

    monkeypatch.setattr("app.services.provider_simulator.SigningProviderSimulator.sign", ok_sign)
    try:
        service = SigningService(SessionLocal)
        r = await service.sign_invoice(invoice_id, "ffffffff-ffff-4fff-8fff-ffffffffffff")
        assert r.request_status == "completed"
        await db_session.rollback()
        rows = await db_session.execute(text("SELECT attempt_no, COUNT(*) c FROM invoice_signature_attempts WHERE invoice_id=:id GROUP BY attempt_no"), {"id": invoice_id})
        data = [(int(a), int(c)) for a, c in rows.all()]
        assert data == [(1, 1)]
    finally:
        await _cleanup_invoice(db_session, invoice_id)


@pytest.mark.asyncio
async def test_provider_failure_after_dispatch_marks_reconciliation(client, db_session, monkeypatch):
    invoice_id = await _create_invoice(db_session, "INV-SIGN-503-001")

    async def fail(self, invoice_id: int, idempotency_key: str):
        raise ProviderUnavailableError("Provider unavailable (503)")

    monkeypatch.setattr("app.services.provider_simulator.SigningProviderSimulator.sign", fail)
    try:
        response = await client.post("/api/v1/sign-invoice", json={"invoice_id": invoice_id, "idempotency_key": "11111111-1111-4111-8111-111111111112"})
        # conservative: dispatched then uncertain -> reconciliation_required, surfaced as 202
        assert response.status_code == 202
        detail = response.json()["detail"]
        assert detail["request_status"] == "reconciliation_required"
        assert detail["error_code"] in ("provider_unavailable", "rate_limited", "provider_timeout", "provider_corrupt_response", "unexpected") or detail.get("provider_request_state") == "unknown"
        await db_session.rollback()
        row = await db_session.execute(text("SELECT status, provider_request_state FROM invoice_signature_requests WHERE invoice_id=:id"), {"id": invoice_id})
        status, prs = row.one()
        assert status in ("reconciliation_required", "contingency")
        assert prs == "unknown"
    finally:
        await _cleanup_invoice(db_session, invoice_id)
