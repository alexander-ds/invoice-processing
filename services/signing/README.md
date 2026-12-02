# Signing Service (Etapa 3b)

Microservicio FastAPI para firma simulada de facturas. Independiente de Laravel; comparte MySQL/Redis por infraestructura Docker. MySQL es la autoridad de estado; Redis no se usa como autoridad de idempotencia.

## Endpoints

- `GET /health`
- `POST /api/v1/sign-invoice`
- `GET /api/v1/sign-invoice/{invoice_id}` (consulta MySQL; **nunca** inicia firma)

## Contrato POST

Request:

```json
{
  "invoice_id": 123,
  "idempotency_key": "uuid-opcional"
}
```

Comportamiento de idempotencia:
- Mismo `invoice_id` y misma `idempotency_key`: devuelve estado persistido (idempotente).
- Mismo `invoice_id` y diferente `idempotency_key`: `409` con `error_code=idempotency_key_mismatch`. No devuelve resultado ajeno.
- `processing`/`reconciliation_required`: `202 Accepted` con estado consultable.
- `completed`: `200 OK`.
- Factura no encontrada: `404`.

## Contrato GET

`GET /api/v1/sign-invoice/{invoice_id}` devuelve el estado persistido para: `pending`, `processing`, `completed`, `failed`, `contingency`, `reconciliation_required`, `failed_terminal`, o `404` si no existe.

## Seguridad de recuperación (Etapa 3b)

- Claim atómico con `lock_token` UUID por claim y `lease_expires_at`.
- Fencing: escrituras finales/renovación validan `invoice_id + lock_token + status=processing + lease_expires_at > CURRENT_TIMESTAMP(3)`.
- Renovación de lease rechazada si el lease expiró; no recupera propiedad.
- `provider_request_state` persistido: `not_sent`, `dispatched`, `provider_accepted`, `response_received`, `confirmed`, `unknown`.
- Se persiste `dispatched` antes de la llamada externa. Ventana de incertidumbre: entre persistir `dispatched` y confirmar respuesta; comportamiento conservador.
- Recuperación automática solo para `provider_request_state=not_sent`. Estados inciertos/dispatched/unknown vencidos van a `reconciliation_required`.
- `confirmed` nunca vuelve a `processing`.
- `provider_response` se mantiene separado de metadatos de lease/lock.
- Historial en `invoice_signature_attempts` con `UNIQUE(invoice_signature_request_id, attempt_no)`.

## Limitaciones

- No se afirma exactly-once externa sin soporte real de idempotency/lookup del proveedor.
- Operaciones inciertas requieren reconciliación; no se reintentan automáticamente.
- No hay Redis Streams ni workers de contingencia en esta etapa.

## Desarrollo

```bash
docker compose up -d --build signing
docker compose exec -T signing sh -c "cd /app && PYTHONPATH=/app DB_NAME=invoice_processing_test python -m pytest -q"
```

No ejecutar migraciones sin autorización explícita. No usar `invoice_processing` para pruebas.
