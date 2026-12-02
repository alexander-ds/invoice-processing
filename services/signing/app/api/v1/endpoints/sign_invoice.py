from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.db.session import get_session_factory
from app.services.signing_service import (
    IdempotencyKeyMismatchError,
    InvoiceNotFoundError,
    SignResult,
    SignatureInProgressError,
    SignatureProviderError,
    SigningService,
)

router = APIRouter()


class SignInvoiceRequest(BaseModel):
    invoice_id: int = Field(..., gt=0)
    idempotency_key: str | None = Field(default=None, max_length=128)


class SignInvoiceResponse(BaseModel):
    invoice_id: int
    idempotency_key: str
    status: str
    request_status: str
    provider_request_state: str
    signature: str | None = None
    provider: str
    provider_reference: str | None = None
    signed_at: str | None = None
    reused: bool
    attempts: int
    next_retry_at: str | None = None
    last_error_code: str | None = None
    last_error: str | None = None
    lease_expires_at: str | None = None
    completed_at: str | None = None
    reconciliation_required: bool = False


def get_signing_service() -> SigningService:
    return SigningService(get_session_factory())


def _response(result: SignResult) -> SignInvoiceResponse:
    payload = result.to_dict()
    payload["reconciliation_required"] = result.request_status == "reconciliation_required"
    return SignInvoiceResponse(**payload)


@router.post("/sign-invoice", response_model=SignInvoiceResponse, status_code=status.HTTP_200_OK)
async def sign_invoice(payload: SignInvoiceRequest, service: SigningService = Depends(get_signing_service)) -> SignInvoiceResponse:
    try:
        result: SignResult = await service.sign_invoice(payload.invoice_id, payload.idempotency_key)
    except InvoiceNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except IdempotencyKeyMismatchError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": str(exc),
                "error_code": "idempotency_key_mismatch",
                "invoice_id": exc.invoice_id,
                "stored_idempotency_key": exc.stored_key,
                "received_idempotency_key": exc.received_key,
            },
        ) from exc
    except SignatureInProgressError as exc:
        status_result = await service.get_status(exc.invoice_id)
        detail = status_result.to_dict() if status_result else {
            "invoice_id": exc.invoice_id,
            "idempotency_key": exc.idempotency_key,
            "request_status": exc.status,
            "status": exc.status,
        }
        detail["message"] = "Signature request in progress"
        detail["reconciliation_required"] = detail.get("request_status") == "reconciliation_required"
        raise HTTPException(status_code=status.HTTP_202_ACCEPTED, detail=detail) from exc
    except SignatureProviderError as exc:
        status_result = await service.get_status(payload.invoice_id)
        detail = status_result.to_dict() if status_result else {"invoice_id": payload.invoice_id}
        detail["message"] = str(exc)
        detail["error_code"] = exc.error_code
        detail["reconciliation_required"] = detail.get("request_status") == "reconciliation_required"
        code = status.HTTP_202_ACCEPTED if detail.get("request_status") in {"processing", "reconciliation_required"} else exc.status_code
        raise HTTPException(status_code=code, detail=detail) from exc

    return _response(result)


@router.get("/sign-invoice/{invoice_id}", response_model=SignInvoiceResponse)
async def get_sign_invoice_status(invoice_id: int, service: SigningService = Depends(get_signing_service)) -> SignInvoiceResponse:
    result = await service.get_status(invoice_id)
    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Signature request not found")
    return _response(result)
