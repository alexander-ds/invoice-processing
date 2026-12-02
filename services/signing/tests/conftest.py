import os
from collections.abc import AsyncGenerator

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

os.environ.setdefault("DB_HOST", os.getenv("SIGNING_DB_HOST", "mysql"))
os.environ.setdefault("DB_PORT", os.getenv("SIGNING_DB_PORT", "3306"))
os.environ.setdefault("DB_USER", os.getenv("SIGNING_DB_USER", "invoice_user"))
os.environ.setdefault("DB_PASSWORD", os.getenv("SIGNING_DB_PASSWORD", "local_dev_db_password"))
os.environ.setdefault("DB_NAME", os.getenv("SIGNING_DB_NAME", "invoice_processing_test"))

from app import db  # noqa: E402
from app.db import session as db_session_module  # noqa: E402
from app.main import app  # noqa: E402
from app.api.v1.endpoints.sign_invoice import get_signing_service  # noqa: E402
from app.services.signing_service import SigningService  # noqa: E402


REQUIRED_COLUMNS = {
    "lock_owner": "ALTER TABLE invoice_signature_requests ADD COLUMN lock_owner VARCHAR(64) NULL AFTER status",
    "lock_token": "ALTER TABLE invoice_signature_requests ADD COLUMN lock_token CHAR(36) NULL AFTER lock_owner",
    "lease_expires_at": "ALTER TABLE invoice_signature_requests ADD COLUMN lease_expires_at TIMESTAMP(3) NULL AFTER lock_token",
    "locked_at": "ALTER TABLE invoice_signature_requests ADD COLUMN locked_at TIMESTAMP(3) NULL AFTER lease_expires_at",
    "attempts": "ALTER TABLE invoice_signature_requests ADD COLUMN attempts SMALLINT UNSIGNED NOT NULL DEFAULT 0 AFTER locked_at",
    "next_retry_at": "ALTER TABLE invoice_signature_requests ADD COLUMN next_retry_at TIMESTAMP(3) NULL AFTER attempts",
    "last_error_code": "ALTER TABLE invoice_signature_requests ADD COLUMN last_error_code VARCHAR(64) NULL AFTER next_retry_at",
    "last_error": "ALTER TABLE invoice_signature_requests ADD COLUMN last_error TEXT NULL AFTER last_error_code",
    "completed_at": "ALTER TABLE invoice_signature_requests ADD COLUMN completed_at TIMESTAMP(3) NULL AFTER last_error",
    "provider_reference": "ALTER TABLE invoice_signature_requests ADD COLUMN provider_reference VARCHAR(128) NULL AFTER completed_at",
    "provider_request_state": "ALTER TABLE invoice_signature_requests ADD COLUMN provider_request_state VARCHAR(32) NOT NULL DEFAULT 'not_sent' AFTER provider_reference",
    "provider_idempotency_key": "ALTER TABLE invoice_signature_requests ADD COLUMN provider_idempotency_key VARCHAR(128) NULL AFTER provider_request_state",
    "dispatched_at": "ALTER TABLE invoice_signature_requests ADD COLUMN dispatched_at TIMESTAMP(3) NULL AFTER provider_idempotency_key",
}

ATTEMPTS_DDL = """
CREATE TABLE IF NOT EXISTS invoice_signature_attempts (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  invoice_signature_request_id BIGINT UNSIGNED NOT NULL,
  invoice_id BIGINT UNSIGNED NOT NULL,
  attempt_no SMALLINT UNSIGNED NOT NULL,
  lock_owner VARCHAR(64) NULL,
  lock_token CHAR(36) NULL,
  provider_idempotency_key VARCHAR(128) NULL,
  provider_request_state_before VARCHAR(32) NULL,
  provider_request_state_after VARCHAR(32) NULL,
  result_state VARCHAR(32) NOT NULL,
  error_code VARCHAR(64) NULL,
  error_message TEXT NULL,
  provider_reference VARCHAR(128) NULL,
  provider_response_snapshot JSON NULL,
  started_at TIMESTAMP(3) NULL,
  dispatched_at TIMESTAMP(3) NULL,
  finished_at TIMESTAMP(3) NULL,
  lease_expires_at TIMESTAMP(3) NULL,
  created_at TIMESTAMP(3) NULL,
  updated_at TIMESTAMP(3) NULL,
  UNIQUE KEY isr_attempt_unique (invoice_signature_request_id, attempt_no),
  KEY isr_attempt_invoice_created_idx (invoice_id, created_at),
  CONSTRAINT isr_attempt_request_fk FOREIGN KEY (invoice_signature_request_id) REFERENCES invoice_signature_requests(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
"""


INVOICES_DDL = """
CREATE TABLE IF NOT EXISTS invoices (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  invoice_number VARCHAR(64) NOT NULL UNIQUE,
  status VARCHAR(24) NOT NULL DEFAULT 'pending',
  locked_at DATETIME NULL,
  lock_token VARCHAR(36) NULL,
  attempts INT NOT NULL DEFAULT 0,
  processed_at DATETIME NULL,
  signed_at DATETIME NULL,
  created_at DATETIME NULL,
  updated_at DATETIME NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
"""

REQUESTS_DDL = """
CREATE TABLE IF NOT EXISTS invoice_signature_requests (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  invoice_id BIGINT UNSIGNED NOT NULL,
  idempotency_key CHAR(36) NOT NULL,
  status VARCHAR(24) NOT NULL DEFAULT 'pending',
  provider_response JSON NULL,
  created_at TIMESTAMP NULL,
  updated_at TIMESTAMP NULL,
  UNIQUE KEY invoice_signature_requests_invoice_id_unique (invoice_id),
  UNIQUE KEY invoice_signature_requests_idempotency_key_unique (idempotency_key),
  CONSTRAINT invoice_signature_requests_invoice_id_foreign FOREIGN KEY (invoice_id) REFERENCES invoices(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
"""


async def _ensure_test_schema(engine):
    db_name = os.environ["DB_NAME"]
    if db_name != "invoice_processing_test":
        raise RuntimeError(f"Refusing to alter schema on non-test DB: {db_name}")
    async with engine.begin() as conn:
        await conn.execute(text(INVOICES_DDL))
        await conn.execute(text(REQUESTS_DDL))
        rows = await conn.execute(text("""
            SELECT COLUMN_NAME FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = :db AND TABLE_NAME = 'invoice_signature_requests'
        """), {"db": db_name})
        existing = {r[0] for r in rows.fetchall()}
        for col, ddl in REQUIRED_COLUMNS.items():
            if col not in existing:
                await conn.execute(text(ddl))
        await conn.execute(text(ATTEMPTS_DDL))


@pytest_asyncio.fixture
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    db_url = (
        f"mysql+asyncmy://{os.environ['DB_USER']}:{os.environ['DB_PASSWORD']}"
        f"@{os.environ['DB_HOST']}:{os.environ['DB_PORT']}/{os.environ['DB_NAME']}"
    )
    engine = create_async_engine(db_url, pool_pre_ping=True)
    await _ensure_test_schema(engine)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    old_engine = db_session_module.engine
    old_factory = db_session_module.SessionLocal
    db_session_module.engine = engine
    db_session_module.SessionLocal = session_factory

    async with session_factory() as session:
        yield session

    db_session_module.engine = old_engine
    db_session_module.SessionLocal = old_factory
    await engine.dispose()


@pytest_asyncio.fixture
async def client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    app.dependency_overrides[get_signing_service] = lambda: SigningService(db_session_module.get_session_factory())
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()
