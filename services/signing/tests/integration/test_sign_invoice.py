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
async def test_fencing_old_token_cannot_renew(db_session):
    from app.db.repositories.signature_requests import SignatureRequestRepository
    from app.db.session import SessionLocal

    invoice_id = await _create_invoice(db_session, "INV-SIGN-FENCE-RENEW-001")
    try:
        current_token = "99999999-9999-4999-8999-999999999993"
        lease_expires_at = UTCNOW() + timedelta(seconds=30)
        await _insert_request(
            db_session,
            invoice_id=invoice_id,
            idempotency_key="99999999-9999-4999-8999-999999999994",
            status="processing",
            provider_request_state="not_sent",
            attempts=1,
            lock_owner="new",
            lock_token=current_token,
            lease_expires_at=lease_expires_at,
        )
        async with SessionLocal() as s:
            repo = SignatureRequestRepository(s)
            ok = await repo.renew_lease(invoice_id=invoice_id, lock_token="old-token", lease_ttl_seconds=300)
        assert ok is False

        await db_session.rollback()
        row = await db_session.execute(
            text("SELECT lock_token, lease_expires_at, status, provider_request_state FROM invoice_signature_requests WHERE invoice_id=:id"),
            {"id": invoice_id},
        )
        lock_token, lease_after, status, prs = row.one()
        assert lock_token == current_token
        assert status == "processing"
        assert prs == "not_sent"
        assert lease_after is not None
        # DB row should remain unchanged by old-token renew attempt.
        assert abs((lease_after - lease_expires_at).total_seconds()) < 2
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
    from app.db.repositories.signature_requests import SignatureRequestRepository
    from app.db.session import SessionLocal

    invoice_id = await _create_invoice(db_session, "INV-SIGN-CRASH-PRE-001")
    provider_calls = {"count": 0}
    original_mark_dispatched = SignatureRequestRepository.mark_dispatched

    async def ok_sign(self, invoice_id: int, idempotency_key: str):
        provider_calls["count"] += 1
        return ProviderResult(signature="should-not-happen", provider_reference="ref", signed_at="2026-12-02T00:00:00Z")

    async def fail_before_dispatch(self, **kwargs):
        raise RuntimeError("boom before dispatch persist")

    monkeypatch.setattr("app.services.provider_simulator.SigningProviderSimulator.sign", ok_sign)
    monkeypatch.setattr(SignatureRequestRepository, "mark_dispatched", fail_before_dispatch)
    try:
        service = SigningService(SessionLocal)
        with pytest.raises(RuntimeError, match="boom before dispatch persist"):
            await service.sign_invoice(invoice_id, "dddddddd-dddd-4ddd-8ddd-dddddddddddd")

        assert provider_calls["count"] == 0
        await db_session.rollback()
        row = await db_session.execute(
            text(
                "SELECT status, provider_request_state, attempts, dispatched_at "
                "FROM invoice_signature_requests WHERE invoice_id=:id"
            ),
            {"id": invoice_id},
        )
        status, prs, attempts, dispatched_at = row.one()
        assert prs == "not_sent"
        assert dispatched_at is None
        assert status in ("failed", "processing")
        if status == "processing":
            # Safe/coherent pre-dispatch state: still claim-owned, never dispatched.
            assert prs == "not_sent"
        assert int(attempts) >= 1

        attempts_rows = await db_session.execute(
            text(
                "SELECT provider_request_state_after, result_state "
                "FROM invoice_signature_attempts WHERE invoice_id=:id"
            ),
            {"id": invoice_id},
        )
        for after_state, result_state in attempts_rows.all():
            assert after_state != "dispatched"
            assert result_state != "dispatched"
    finally:
        monkeypatch.setattr(SignatureRequestRepository, "mark_dispatched", original_mark_dispatched)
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
async def test_attempt_history_unique_constraint_enforced(db_session):
    from sqlalchemy.exc import IntegrityError

    invoice_id = await _create_invoice(db_session, "INV-SIGN-HIST-UNIQUE-001")
    request_id = await _insert_request(
        db_session,
        invoice_id=invoice_id,
        idempotency_key="12121212-1212-4121-8121-121212121212",
        status="processing",
        provider_request_state="dispatched",
        attempts=1,
        lock_owner="w",
        lock_token="12121212-1212-4121-8121-121212121213",
        lease_expires_at=UTCNOW() + timedelta(seconds=30),
    )
    try:
        insert_sql = text("""
            INSERT INTO invoice_signature_attempts
            (invoice_signature_request_id, invoice_id, attempt_no, result_state, created_at, updated_at)
            VALUES (:request_id, :invoice_id, :attempt_no, 'completed', :now, :now)
        """)
        now = UTCNOW()
        await db_session.execute(insert_sql, {"request_id": request_id, "invoice_id": invoice_id, "attempt_no": 1, "now": now})
        await db_session.commit()

        with pytest.raises(IntegrityError):
            await db_session.execute(insert_sql, {"request_id": request_id, "invoice_id": invoice_id, "attempt_no": 1, "now": now})
            await db_session.commit()
        await db_session.rollback()

        count = await db_session.execute(
            text(
                "SELECT COUNT(*) FROM invoice_signature_attempts "
                "WHERE invoice_signature_request_id=:request_id AND attempt_no=1"
            ),
            {"request_id": request_id},
        )
        assert int(count.scalar_one()) == 1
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

from pathlib import Path


def _migration_path() -> Path:
    import os

    env = os.environ.get("STAGE3B_MIGRATION_PATH", "")
    candidates = []
    if env:
        candidates.append(Path(env))
    resolved = Path(__file__).resolve()
    # Try common layouts: repo tests, /app/tests, /tmp, etc.
    for parent in list(resolved.parents)[:8]:
        candidates.append(parent / "database" / "migrations" / "2026_12_03_000001_add_lease_and_recovery_fields_to_invoice_signature_requests_table.php")
    candidates.extend([
        Path("/app/database/migrations/2026_12_03_000001_add_lease_and_recovery_fields_to_invoice_signature_requests_table.php"),
        Path("/var/www/html/database/migrations/2026_12_03_000001_add_lease_and_recovery_fields_to_invoice_signature_requests_table.php"),
        Path("/tmp/2026_12_03_000001_add_lease_and_recovery_fields_to_invoice_signature_requests_table.php"),
    ])
    for c in candidates:
        if c.exists():
            return c
    raise AssertionError(f"Stage 3b migration not found. Tried: {candidates}")


def _load_migration_backfill_sql() -> tuple[str, str, str]:
    """Extract the exact backfill expressions/SQL from the Stage 3b migration."""
    import re

    content = _migration_path().read_text(encoding="utf-8")

    processing_match = re.search(
        r"DB::table\('invoice_signature_requests'\)\s*->where\('status', 'processing'\)\s*->update\(\[(.*?)\]\);",
        content,
        re.S,
    )
    completed_confirmed_match = re.search(r"DB::statement\(<<<'SQL'\n(.*?)\n\s*SQL\);", content, re.S)
    completed_unknown_match = re.search(
        r"DB::table\('invoice_signature_requests'\)\s*->where\('status', 'completed'\)\s*->whereRaw\(\"\(provider_request_state IS NULL OR provider_request_state <> 'confirmed'\)\"\)\s*->update\(\[(.*?)\]\);",
        content,
        re.S,
    )
    assert processing_match, "processing backfill not found in migration"
    assert completed_confirmed_match, "completed-confirmed backfill not found in migration"
    assert completed_unknown_match, "completed-unknown backfill not found in migration"

    return processing_match.group(1), completed_confirmed_match.group(1).strip(), completed_unknown_match.group(1)


async def _run_migration_backfill_on_table(db_session, table_name: str) -> None:
    """Run the same migration backfill expressions on an isolated test table.

    The confirmed case uses the exact raw SQL from the migration (table name only adapted).
    The processing/unknown cases reproduce the same field values/conditions from the migration
    as SQL updates, asserting the extracted migration expressions contain those exact values.
    """
    from sqlalchemy import text

    processing_fields, confirmed_sql, unknown_fields = _load_migration_backfill_sql()

    # Guard: extracted expressions must contain the exact migration values/conditions.
    for expected in [
        "'status' => 'reconciliation_required'",
        "'provider_request_state' => 'unknown'",
        "'lock_owner' => null",
        "'lock_token' => null",
        "'lease_expires_at' => null",
        "'locked_at' => null",
        "'next_retry_at' => null",
        "'last_error_code' => 'legacy_processing_backfill'",
        "Backfill conservador: processing legado sin evidencia de dispatch; requiere reconciliaci",
    ]:
        assert expected in processing_fields
    for expected in [
        "'provider_request_state' => 'unknown'",
        "legacy_completed_unverified",
        "Backfill conservador: completed legado sin evidencia fuerte de firma; requiere verificaci",
        "COALESCE(last_error_code, 'legacy_completed_unverified')",
        "COALESCE(last_error, 'Backfill conservador: completed legado sin evidencia fuerte de firma; requiere verificaci",
    ]:
        assert expected in unknown_fields
    assert "provider_request_state IS NULL OR provider_request_state <> 'confirmed'" in _migration_path().read_text(encoding="utf-8")

    # 1) processing legacy -> reconciliation_required/unknown (same values as migration)
    await db_session.execute(text(f"""
        UPDATE {table_name}
        SET status='reconciliation_required',
            provider_request_state='unknown',
            lock_owner=NULL,
            lock_token=NULL,
            lease_expires_at=NULL,
            locked_at=NULL,
            next_retry_at=NULL,
            last_error_code='legacy_processing_backfill',
            last_error='Backfill conservador: processing legado sin evidencia de dispatch; requiere reconciliaci?n',
            updated_at=CURRENT_TIMESTAMP(3)
        WHERE status='processing'
    """))

    # 2) completed with strong evidence -> confirmed (exact SQL from migration, table name replaced)
    confirmed_sql_exact = confirmed_sql.replace("invoice_signature_requests", table_name)
    await db_session.execute(text(confirmed_sql_exact))

    # 3) completed without strong evidence -> unknown (same condition/values as migration)
    await db_session.execute(text(f"""
        UPDATE {table_name}
        SET provider_request_state='unknown',
            last_error_code=COALESCE(last_error_code, 'legacy_completed_unverified'),
            last_error=COALESCE(last_error, 'Backfill conservador: completed legado sin evidencia fuerte de firma; requiere verificaci?n'),
            updated_at=CURRENT_TIMESTAMP(3)
        WHERE status='completed'
          AND (provider_request_state IS NULL OR provider_request_state <> 'confirmed')
    """))
    await db_session.commit()


async def _create_isolated_backfill_table(db_session):
    table = f"tmp_isr_backfill_{uuid.uuid4().hex[:12]}"
    await db_session.execute(text(f"DROP TABLE IF EXISTS {table}"))
    await db_session.execute(text(f"""
        CREATE TABLE {table} (
            id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
            status VARCHAR(24) NOT NULL,
            provider_response JSON NULL,
            lock_owner VARCHAR(64) NULL,
            lock_token CHAR(36) NULL,
            lease_expires_at TIMESTAMP(3) NULL,
            locked_at TIMESTAMP(3) NULL,
            next_retry_at TIMESTAMP(3) NULL,
            last_error_code VARCHAR(64) NULL,
            last_error TEXT NULL,
            provider_request_state VARCHAR(32) NULL,
            updated_at TIMESTAMP(3) NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """))
    await db_session.commit()
    return table


async def _drop_isolated_backfill_table(db_session, table: str):
    assert table.startswith("tmp_isr_backfill_")
    await db_session.execute(text(f"DROP TABLE IF EXISTS {table}"))
    await db_session.commit()


@pytest.mark.asyncio
async def test_migration_backfill_processing_legacy_is_conservative(db_session):
    table = await _create_isolated_backfill_table(db_session)
    try:
        provider_response = {"signature": "sig-legacy", "status": "signed", "provider": "simulated"}
        await db_session.execute(text(f"""
            INSERT INTO {table}
            (status, provider_response, lock_owner, lock_token, lease_expires_at, locked_at, next_retry_at, last_error_code, last_error, provider_request_state, updated_at)
            VALUES ('processing', CAST(:pr AS JSON), 'owner', '11111111-1111-4111-8111-111111111111', CURRENT_TIMESTAMP(3), CURRENT_TIMESTAMP(3), CURRENT_TIMESTAMP(3), NULL, NULL, 'dispatched', CURRENT_TIMESTAMP(3))
        """), {"pr": json.dumps(provider_response)})
        await db_session.commit()

        await _run_migration_backfill_on_table(db_session, table)

        row = await db_session.execute(text(f"""
            SELECT status, provider_request_state, lock_owner, lock_token, lease_expires_at, locked_at, next_retry_at, last_error_code, last_error, CAST(provider_response AS CHAR)
            FROM {table} LIMIT 1
        """))
        status, prs, lock_owner, lock_token, lease, locked_at, next_retry_at, code, err, pr = row.one()
        assert status == "reconciliation_required"
        assert prs == "unknown"
        assert lock_owner is None
        assert lock_token is None
        assert lease is None
        assert locked_at is None
        assert next_retry_at is None
        assert code == "legacy_processing_backfill"
        assert "Backfill conservador" in err
        assert json.loads(pr) == provider_response
    finally:
        await _drop_isolated_backfill_table(db_session, table)


@pytest.mark.asyncio
async def test_migration_backfill_completed_classification(db_session):
    table = await _create_isolated_backfill_table(db_session)
    try:
        cases = [
            ("strong", {"signature": "sig-ok", "status": "signed", "provider": "simulated"}, "completed", "confirmed"),
            ("no_response", None, "completed", "unknown"),
            ("empty_signature", {"signature": "", "status": "signed"}, "completed", "unknown"),
            ("missing_signature", {"status": "signed"}, "completed", "unknown"),
            ("null_signature", {"signature": None, "status": "signed"}, "completed", "unknown"),
            ("wrong_type_signature", {"signature": 123, "status": "signed"}, "completed", "unknown"),
            ("status_not_signed", {"signature": "sig", "status": "error"}, "completed", "unknown"),
            ("null_prs_strong", {"signature": "sig-ok2", "status": "signed"}, "completed", "confirmed"),
            ("null_prs_weak", {"signature": "", "status": "signed"}, "completed", "unknown"),
            ("pending", {"signature": "sig", "status": "signed"}, "pending", None),
            ("failed", {"signature": "sig", "status": "signed"}, "failed", None),
        ]
        for label, provider_response, status, _ in cases:
            await db_session.execute(text(f"""
                INSERT INTO {table} (status, provider_response, provider_request_state, updated_at)
                VALUES (:status, CAST(:pr AS JSON), :prs, CURRENT_TIMESTAMP(3))
            """), {
                "status": status,
                "pr": json.dumps(provider_response) if provider_response is not None else None,
                "prs": None if label in ("null_prs_strong", "null_prs_weak") else ("not_sent" if status != "completed" else "not_sent"),
            })
        await db_session.commit()

        await _run_migration_backfill_on_table(db_session, table)

        rows = await db_session.execute(text(f"SELECT status, provider_request_state, CAST(provider_response AS CHAR) FROM {table} ORDER BY id ASC"))
        results = rows.all()
        by_idx = list(results)
        assert by_idx[0][1] == "confirmed"  # strong
        assert by_idx[1][1] == "unknown"    # no_response
        assert by_idx[2][1] == "unknown"    # empty_signature
        assert by_idx[3][1] == "unknown"    # missing_signature
        assert by_idx[4][1] == "unknown"    # null_signature
        assert by_idx[5][1] == "unknown"    # wrong_type_signature
        assert by_idx[6][1] == "unknown"    # status_not_signed
        assert by_idx[7][1] == "confirmed"  # null_prs_strong
        assert by_idx[8][1] == "unknown"    # null_prs_weak
        assert by_idx[9][0] == "pending" and by_idx[9][1] == "not_sent"
        assert by_idx[10][0] == "failed" and by_idx[10][1] == "not_sent"

        # provider_response preserved exactly for a strong case and for a weak case
        assert json.loads(by_idx[0][2]) == {"signature": "sig-ok", "status": "signed", "provider": "simulated"}
        assert json.loads(by_idx[6][2]) == {"signature": "sig", "status": "error"}
    finally:
        await _drop_isolated_backfill_table(db_session, table)
