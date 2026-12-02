# Resultados de comandos y arquitectura actual

Documento generado para registrar el estado de **Etapa 1 (estructura de base de datos)**, **Etapa 2 (procesamiento concurrente)**, **Etapa 3a (servicio FastAPI de firma)** y **Etapa 3b (lease/fencing, consulta de estado y recuperación conservadora)** del reto de procesamiento masivo de facturas.  
Las secciones 1-4 corresponden a la Etapa 1; la sección 5 a la Etapa 2; la sección 6 al cierre técnico de Etapa 3a/3b. No incluye publicación a Redis Streams ni workers de consumo (pendiente).

## 1. Contexto de ejecución

- Entorno: Docker Compose, PHP dentro del contenedor `app`, MySQL 8.
- BD desarrollo: `invoice_processing`.
- BD tests: `invoice_processing_test` (configurada por `phpunit.xml` con overrides `env force="true"` y `<server>`).
- Validación ejecutada el 2026-12-01 (sesión de trabajo actual).
- Nota: para validar el esquema rediseñado sobre un entorno limpio se ejecutó `migrate:fresh --force` en desarrollo. **Este comando elimina tablas**; no debe usarse en entornos con datos reales sin estrategia de migración/versionado.

## 2. Comandos ejecutados y resultados

### 2.1 Migración en estado existente (diagnóstico)

```bash
docker compose exec -T -w /var/www/html app php artisan migrate --force
```

Resultado observado:

```text
INFO  Running migrations.

2026_11_30_000004_create_invoice_signature_requests_table .... 161.33ms DONE

MIGRATE_EXIT=0
```

Inspección posterior de `invoices` en BD existente mostró columnas del esquema anterior (`external_id`, `payload`, `dispatched_at`), por lo que la migración incremental no representaba el esquema final rediseñado.

### 2.2 Migración fresca para validar esquema final

```bash
docker compose exec -T -w /var/www/html app php artisan migrate:fresh --force
```

Resultado real:

```text
Dropping all tables .......................................... 208.00ms DONE

INFO  Preparing database.

Creating migration table ...................................... 34.56ms DONE

INFO  Running migrations.

0001_01_01_000000_create_users_table ......................... 157.53ms DONE
0001_01_01_000001_create_cache_table ......................... 101.63ms DONE
0001_01_01_000002_create_jobs_table .......................... 349.37ms DONE
2026_11_30_000001_create_invoices_table ....................... 89.97ms DONE
2026_11_30_000002_create_outbox_events_table .................. 93.89ms DONE
2026_11_30_000003_create_failed_invoices_table ............... 166.89ms DONE
2026_11_30_000004_create_invoice_signature_requests_table .... 156.15ms DONE

FRESH_EXIT=0
```

### 2.3 Verificación de tablas, índices, unicidades y FKs (MySQL real)

Comandos:

```bash
docker compose exec -T mysql mysql --no-defaults -uroot -p'***' -e "USE invoice_processing; SHOW CREATE TABLE invoices\G"
docker compose exec -T mysql mysql --no-defaults -uroot -p'***' -e "USE invoice_processing; SHOW CREATE TABLE outbox_events\G"
docker compose exec -T mysql mysql --no-defaults -uroot -p'***' -e "USE invoice_processing; SHOW CREATE TABLE failed_invoices\G"
docker compose exec -T mysql mysql --no-defaults -uroot -p'***' -e "USE invoice_processing; SHOW CREATE TABLE invoice_signature_requests\G"
```

Resultado verificado (resumen):

#### `invoices`
- Columnas: `invoice_number` varchar(64), `status` varchar(24) default `pending`, `locked_at` timestamp null, `lock_token` char(36) null, `attempts` smallint unsigned default 0, `processed_at` timestamp null, `signed_at` timestamp null, timestamps.
- `PRIMARY KEY (id)`
- `UNIQUE KEY invoices_invoice_number_unique (invoice_number)`
- `KEY invoices_status_id_index (status,id)`
- `KEY invoices_status_locked_at_index (status,locked_at)`

#### `outbox_events`
- Columnas: `event_uuid` char(36), `aggregate_type` varchar(64), `aggregate_id` bigint unsigned, `event_type` varchar(64), `payload` json, `available_at` timestamp default CURRENT_TIMESTAMP, `published_at` timestamp null, `attempts` smallint unsigned default 0, `last_error` text null, timestamps.
- `PRIMARY KEY (id)`
- `UNIQUE KEY outbox_events_event_uuid_unique (event_uuid)`
- `KEY outbox_events_published_at_available_at_index (published_at,available_at)`
- `KEY outbox_events_aggregate_type_aggregate_id_index (aggregate_type,aggregate_id)`

#### `failed_invoices`
- Columnas: `invoice_id` bigint unsigned, `reason` text, `attempts` smallint unsigned default 0, `next_retry_at` timestamp null, `status` varchar(24) default `pending`, `last_error` text null, timestamps.
- `PRIMARY KEY (id)`
- `UNIQUE KEY failed_invoices_invoice_id_unique (invoice_id)`
- `KEY failed_invoices_status_next_retry_at_index (status,next_retry_at)`
- `CONSTRAINT failed_invoices_invoice_id_foreign FOREIGN KEY (invoice_id) REFERENCES invoices (id) ON DELETE CASCADE`

#### `invoice_signature_requests`
- Columnas: `invoice_id` bigint unsigned, `idempotency_key` char(36), `status` varchar(24) default `pending`, `provider_response` json null, timestamps.
- `PRIMARY KEY (id)`
- `UNIQUE KEY invoice_signature_requests_invoice_id_unique (invoice_id)`
- `UNIQUE KEY invoice_signature_requests_idempotency_key_unique (idempotency_key)`
- `CONSTRAINT invoice_signature_requests_invoice_id_foreign FOREIGN KEY (invoice_id) REFERENCES invoices (id) ON DELETE CASCADE`

### 2.4 Pruebas de dominio (Invoices)

```bash
docker compose exec -T -w /var/www/html app php artisan test --filter=Invoices
```

Resultado real:

```text
PASS  Tests\Feature\Invoices\InvoiceModelTest
✓ invoice persists with casts and relations

PASS  Tests\Feature\Invoices\InvoiceRecoveryServiceTest
✓ recovery service is deferred to processing stage

PASS  Tests\Feature\Invoices\InvoiceSchemaTest
✓ invoice number is unique
✓ outbox event uuid is unique
✓ failed invoice is unique per invoice
✓ signature request is unique per invoice and idempotency key
✓ foreign keys and cascade delete
✓ invoice cascade deletes related rows
✓ required indexes exist

PASS  Tests\Feature\Invoices\InvoicesDispatchCommandTest
✓ dispatch command is deferred to processing stage

PASS  Tests\Feature\Invoices\MySqlConnectionTest
✓ application connects to mysql
✓ expected invoice tables exist

Tests: 11 passed, 29 assertions
TEST_EXIT=0
```

### 2.5 Suite completa

```bash
docker compose exec -T -w /var/www/html app php artisan test
```

Resultado real:

```text
PASS  Tests\Unit\ExampleTest
✓ that true is true

PASS  Tests\Feature\ExampleTest
✓ the application returns a successful response

PASS  Tests\Feature\Invoices\InvoiceModelTest
✓ invoice persists with casts and relations

PASS  Tests\Feature\Invoices\InvoiceRecoveryServiceTest
✓ recovery service is deferred to processing stage

PASS  Tests\Feature\Invoices\InvoiceSchemaTest
✓ invoice number is unique
✓ outbox event uuid is unique
✓ failed invoice is unique per invoice
✓ signature request is unique per invoice and idempotency key
✓ foreign keys and cascade delete
✓ invoice cascade deletes related rows
✓ required indexes exist

PASS  Tests\Feature\Invoices\InvoicesDispatchCommandTest
✓ dispatch command is deferred to processing stage

PASS  Tests\Feature\Invoices\MySqlConnectionTest
✓ application connects to mysql
✓ expected invoice tables exist

Tests: 13 passed, 31 assertions
TEST_EXIT=0
```

### 2.6 Formato (Pint)

```bash
docker compose exec -T -w /var/www/html -e HOME=/tmp app php vendor/bin/pint --test
docker compose exec -T -w /var/www/html -e HOME=/tmp app php vendor/bin/pint
docker compose exec -T -w /var/www/html app php artisan test
```

Resultado real:

- `pint --test`: **FAIL** inicial, 56 files, 3 style issues (`app/Models/Invoice.php`, `app/Models/OutboxEvent.php`, `tests/Feature/Invoices/InvoiceRecoveryServiceTest.php`).
- `pint`: **FIXED** los 3 issues.
- Suite completa tras Pint: **13 passed, 31 assertions, TEST_EXIT=0**.

## 3. Arquitectura actual

La arquitectura actual cubre **persistencia e invariantes de dominio**; la ejecución concurrente/externa queda diferida.

### 3.1 Capas y responsabilidades

| Capa | Componentes | Responsabilidad actual | Estado |
|---|---|---|---|
| Migraciones | `database/migrations/2026_11_30_000001..0004_*` | Definen esquema MySQL 8, índices, unicidades y FKs. | Implementado |
| Modelos Eloquent | `Invoice`, `OutboxEvent`, `FailedInvoice`, `InvoiceSignatureRequest` | Mapeo ORM, `$fillable`, casts y relaciones. Sin lógica de procesamiento. | Implementado |
| Factories | `database/factories/*Invoice*Factory.php` | Datos de prueba consistentes con el esquema. | Implementado |
| Repositorio | `InvoiceRepositoryInterface`, `EloquentInvoiceRepository` | Contrato mínimo y consulta de IDs pendientes con `cursor()` + `lockForUpdate` por ID. | Esqueleto compatible |
| Servicios | `InvoiceDispatchService`, `InvoiceRecoveryService` | Puntos de extensión para etapas futuras. | Diferido (sin lógica) |
| Comando | `InvoicesDispatchCommand` (`invoices:dispatch`) | Interfaz CLI existente; invoca servicio, pero el servicio no procesa externamente. | Esqueleto |
| Configuración | `config/invoices.php` | Parámetros de batch/recovery/outbox; `memory_limit` por job documentado. | Definido |
| Tests | `tests/Feature/Invoices/*` | Verifican conexión MySQL, tablas, unicidad, FKs/cascade, índices y compatibilidad básica. | Implementado |

### 3.2 Modelo de datos

#### `invoices` (entidad transaccional)
- **Función**: representar la factura y su estado de procesamiento/firma.
- **Campos clave**: `invoice_number` único, `status`, `locked_at`, `lock_token`, `attempts`, `processed_at`, `signed_at`.
- **Uso previsto**: claim concurrente seguro por workers; control de lock expirado; trazabilidad de intentos.

#### `outbox_events` (Transactional Outbox)
- **Función**: persistir eventos a publicar en la misma BD, desacoplando BD de broker.
- **Campos clave**: `event_uuid`, `aggregate_type`, `aggregate_id`, `event_type`, `payload`, `available_at`, `published_at`, `attempts`, `last_error`.
- **Uso previsto**: poller transaccional que publique pendientes disponibles; idempotencia por `event_uuid`.

#### `failed_invoices` (fallos/reintentos)
- **Función**: concentrar fallos por factura para recovery/retry.
- **Campos clave**: `invoice_id` único FK cascade, `reason`, `attempts`, `next_retry_at`, `status`, `last_error`.
- **Uso previsto**: reintentos programados sin duplicar registro por factura.

#### `invoice_signature_requests` (idempotencia de firma)
- **Función**: evitar firmas duplicadas ante reintentos/redelivery.
- **Campos clave**: `invoice_id` único FK cascade, `idempotency_key` único, `status`, `provider_response`.
- **Uso previsto**: registrar solicitud/respuesta del proveedor de firma con clave idempotente.

### 3.3 Relaciones Eloquent

- `Invoice hasOne FailedInvoice`
- `Invoice hasOne InvoiceSignatureRequest`
- `Invoice hasMany OutboxEvent` (por `aggregate_id`, filtrado lógico por `aggregate_type = 'invoice'` en consultas futuras; no hay FK porque el outbox es genérico).
- `FailedInvoice belongsTo Invoice`
- `InvoiceSignatureRequest belongsTo Invoice`

### 3.4 Decisiones de diseño relevantes

- **Integridad en BD**: unicidades y FKs hacen cumplir invariantes aunque falle la capa de aplicación.
- **Concurrencia preparada**: `status/locked_at/lock_token` e índices `(status,id)` y `(status,locked_at)` soportan claim y detección de locks expirados.
- **Outbox desacoplado**: sin FK a `invoices` para permitir agregados futuros; índice `(published_at, available_at)` optimiza pendientes disponibles.
- **Idempotencia**: `event_uuid` para eventos; `idempotency_key` para firma; `failed_invoices.invoice_id` único para un registro de fallo por factura.
- **Memoria/escala**: consultas de repositorio usan `select` acotado + `cursor`; no se cargan colecciones grandes. El procesamiento de 250k debe usar lotes/chunks en la siguiente etapa.
- **Sin lógica de procesamiento**: modelos sin efectos externos; servicios/comando quedan como esqueleto.

## 4. Limitaciones conocidas / siguientes pasos

- No se implementó comando de procesamiento real, workers, publicación a Redis, consumo FastAPI ni firma externa.
- `InvoicesDispatchCommand` y servicios antiguos fueron reducidos a esqueletos compatibles; la lógica de despacho/recovery se implementará en la siguiente etapa con transacciones y locking real.
- La compatibilidad con 32 MB **no está probada** para el procesamiento real de 250k; solo se mantiene la decisión de aplicarlo por job con `php -d memory_limit=32M`.
- Validación de migración se realizó con `migrate:fresh` en desarrollo por cambio de esquema; para datos existentes se requiere plan de migración incremental.
- Cambios actuales no están committeados/pusheados en este documento; el push SSH sigue bloqueado hasta registrar la clave pública en GitHub.

---

## 5. Etapa 2: procesamiento concurrente de facturas

Fecha de validación: 2026-12-02.

### 5.1 Archivos creados y modificados

**Modificados**
- `app/Console/Commands/InvoicesDispatchCommand.php` — comando `invoices:dispatch`; default `--max-batches=0` (agota pendientes), reporta métricas reales.
- `app/Services/Invoices/InvoiceDispatchService.php` — reclamo concurrente con `SELECT ... FOR UPDATE SKIP LOCKED`, transacción corta, actualización por lote, inserción masiva en `outbox_events`, métricas.
- `app/Services/Invoices/InvoiceRecoveryService.php` — recuperación de locks expirados por lote; `guardedUpdate()` con fencing por `lock_token`.
- `app/Providers/AppServiceProvider.php` — binding `InvoiceRepositoryInterface -> EloquentInvoiceRepository` (se mantiene compatibilidad).
- `config/invoices.php` — agregó `recovery.lock_timeout_seconds`.
- `tests/Feature/Invoices/InvoicesDispatchCommandTest.php` — prueba real del comando.
- `tests/Feature/Invoices/InvoiceRecoveryServiceTest.php` — recuperación de expirados + rechazo de token antiguo.

**Creados**
- `app/Console/Commands/InvoicesSeedTestCommand.php` — `invoices:seed-test` con inserción masiva por lotes, sin Eloquent masivo.
- `tests/Feature/Invoices/InvoiceDispatchServiceTest.php` — claim, idempotencia, lock_token, atomicidad ante fallo, no duplicidad de eventos, métricas.
- `tests/Feature/Invoices/InvoiceConcurrencyTest.php` — prueba de concurrencia real con dos procesos PHP contra MySQL real; seed test.

**No se cambió el esquema** (migraciones existentes ya cubren los campos requeridos: `status`, `locked_at`, `lock_token`, `attempts`, `event_uuid`, etc.). No se implementó FastAPI, Redis, publicación externa ni firma.

### 5.2 Estrategia de concurrencia

- **Unidad de trabajo = lote**. Cada lote corre en una transacción corta (`DB::transaction`, reintentos configurables `invoices.dispatch.transaction_attempts`).
- **Claim atómico**: dentro de la transacción se seleccionan IDs pendientes con `FOR UPDATE SKIP LOCKED`, se actualizan por lote a `processing` y se insertan eventos outbox en la misma transacción.
- **Sin offset**: siempre `WHERE status='pending' ORDER BY id LIMIT ?`; los reclamos avanzan naturalmente porque las filas reclamadas ya no están `pending` y las bloqueadas son saltadas por `SKIP LOCKED`.
- **Sin carga masiva**: no se hace `get()` de 250k; solo se traen filas del lote (`id, invoice_number`). Los arrays de IDs/eventos se limitan al lote y se liberan al salir del ciclo.
- **Actualización masiva**: un `UPDATE ... WHERE id IN (...)` por lote, no un update por factura.
- **Outbox en la misma transacción**: si falla el insert de eventos, hace rollback y las facturas vuelven a `pending`/estado anterior; no queda `processing` sin evento.
- **Sin llamadas externas en transacción**: no hay Redis/FastAPI.

### 5.3 Uso de `SKIP LOCKED`

Consulta de claim:

```sql
SELECT id, invoice_number
FROM invoices
WHERE status = ?
ORDER BY id
LIMIT ?
FOR UPDATE SKIP LOCKED
```

- `FOR UPDATE` bloquea las filas seleccionadas para esta transacción.
- `SKIP LOCKED` hace que otro worker ignore filas ya bloqueadas por otra transacción, en vez de esperar. Esto evita contención y reduce deadlocks en el patrón de cola.
- Como cada worker toma solo filas no bloqueadas y `pending`, dos procesos concurrentes no reclaman la misma factura.

### 5.4 Cómo funciona el `lock_token`

- Al reclamar un lote se genera un `lock_token` UUID (`Str::uuid()`), se asigna a las facturas reclamadas y se incluye en el payload del outbox.
- `lock_token` identifica al propietario/claim actual de la factura. Si el proceso muere, el lock expira por `locked_at`.
- **Recovery**: `InvoiceRecoveryService::recoverExpiredBatch()` selecciona `processing` con `locked_at <= cutoff` usando `FOR UPDATE SKIP LOCKED`, y las devuelve a `pending` limpiando `locked_at` y `lock_token`.
- **Fencing**: `guardedUpdate($invoiceId, $lockToken, $attributes)` solo actualiza si `id`, `lock_token` y `status=processing` coinciden:

```sql
UPDATE invoices SET ... WHERE id = ? AND lock_token = ? AND status = ?
```

Si otro proceso reclamó/reclamará la factura con un token nuevo, el token antiguo afecta 0 filas. No se recuperan ni modifican facturas `signed/completed`.

### 5.5 Comandos exactos

Sembrar datos de prueba (inserción masiva, sin borrar existentes):

```bash
docker compose exec -T -w /var/www/html app php artisan invoices:seed-test --count=250000 --chunk=1000
```

Despachar/reclamar pendientes (funciona con 32M por proceso):

```bash
docker compose exec -T -w /var/www/html app php -d memory_limit=32M artisan invoices:dispatch --batch=500 --max-batches=0
```

Opciones útiles:
- `--batch=500` tamaño de lote.
- `--max-batches=0` agota todos los pendientes; `>0` limita lotes por ejecución.
- Seed: `--count`, `--chunk`.

### 5.6 Pruebas ejecutadas y resultados reales

Ejecutadas en Docker/MySQL real (`invoice_processing_test`, forzado por `phpunit.xml`).

1. **Dispatch service**
   ```bash
   docker compose exec -T -w /var/www/html app php artisan test --filter=InvoiceDispatchServiceTest
   ```
   Resultado: **PASS, 6 passed, 51 assertions, EXIT=0**.  
   Cubre: claim + status processing + outbox; no doble claim; lock_token propietario; rollback sin cambios parciales; no duplicación de eventos; métricas.

2. **Recovery service**
   ```bash
   docker compose exec -T -w /var/www/html app php artisan test --filter=InvoiceRecoveryServiceTest
   ```
   Resultado: **PASS, 2 passed, 9 assertions, EXIT=0**.  
   Cubre: recupera solo processing con lock expirado; token antiguo no modifica factura reclamada.

3. **Comando dispatch**
   ```bash
   docker compose exec -T -w /var/www/html app php artisan test --filter=InvoicesDispatchCommandTest
   ```
   Resultado: **PASS, 1 passed, 5 assertions, EXIT=0**.

4. **Concurrencia real (MySQL, dos procesos)**
   ```bash
   docker compose exec -T -w /var/www/html app php artisan test --filter=InvoiceConcurrencyTest
   ```
   Resultado: **PASS, 2 passed, 10 assertions, EXIT=0**.  
   Cubre: dos procesos `php artisan invoices:dispatch` concurrentes contra la misma BD de test no duplican claims/eventos; seed inserta cantidad solicitada sin duplicar invoice_number.  
   Nota: esta prueba usa `Process` con env explícito de BD test y `truncate` (no transacción de PHPUnit) porque requiere visibilidad entre procesos.

5. **Suite Invoices completa**
   ```bash
   docker compose exec -T -w /var/www/html app php artisan test --filter=Invoices
   ```
   Resultado: **PASS, 20 passed, 102 assertions, EXIT=0**.

6. **Suite completa**
   ```bash
   docker compose exec -T -w /var/www/html app php artisan test
   ```
   Resultado: **PASS, 22 passed, 104 assertions, EXIT=0**.

7. **Pint**
   ```bash
   docker compose exec -T -w /var/www/html -e HOME=/tmp app php vendor/bin/pint --test
   docker compose exec -T -w /var/www/html -e HOME=/tmp app php vendor/bin/pint
   ```
   Resultado: 1 issue detectado y corregido; Pint OK después.

8. **Smoke 32M real (no 250k)**
   ```bash
   docker compose exec -T -w /var/www/html app sh -lc 'php artisan invoices:seed-test --count=2000 --chunk=500 >/tmp/seed.txt && php -d memory_limit=32M artisan invoices:dispatch --batch=500 --max-batches=0'
   ```
   Resultado real:
   ```text
   Facturas reclamadas: 2000
   Lotes procesados: 4
   Eventos insertados: 2000
   Tiempo total (ms): 490.05
   Memoria pico (bytes): 31457280
   Despacho completado: 2000 factura(s) en 4 lote(s).
   EXIT=0
   ```
   Observación: 31,457,280 bytes pico (~30MB) bajo `-d memory_limit=32M` para 2000 facturas/4 lotes. **No es prueba de 250k**; el diseño es por lotes y no acumula estado global, pero falta benchmark completo de 250k.

### 5.7 Riesgos / limitaciones pendientes

- **250k no ejecutado end-to-end** en esta sesión; solo smoke de 2000 con 32M. Se recomienda benchmark real con `--count=250000` y 3 procesos concurrentes.
- **Deadlocks**: `SKIP LOCKED` + orden por `id` + transacciones cortas reducen riesgo; no se puede garantizar “cero deadlocks” bajo toda condición patológica de MySQL/carga, pero el patrón es el adecuado.
- **Recovery**: implementado y probado a nivel servicio; falta comando/scheduler dedicado si se quiere operación automática en producción.
- **Outbox publisher**: eventos quedan en `outbox_events`; no se publican a Redis todavía (intencional).
- **Firma/FastAPI**: no implementado (intencional).
- **`lock_token` por lote**: elegido por eficiencia (un UUID por lote, menos allocations). Fencing sigue siendo seguro porque la actualización protegida exige token exacto + `processing`; la recuperación limpia token. Si se requiere trazabilidad por factura más fina, se puede cambiar a token por factura con costo mínimo adicional.
- **Dev DB**: el smoke test sembró/despachó 2000 filas en la BD de desarrollo del contenedor; BD de pruebas permanece aislada por `phpunit.xml`.
---

## 6. Cierre t?cnico Etapa 3a / Etapa 3b

Fecha de cierre t?cnico (validaci?n en entorno Docker/test): 2026-12-02.

### 6.1 Resumen por etapa

#### Etapa 2 ? Procesamiento concurrente (Laravel/MySQL)
- `invoices:dispatch` con concurrencia real, lotes configurables (default 500), `--max-batches=0` para agotar pendientes.
- Claim at?mico por lote con `SELECT ... FOR UPDATE SKIP LOCKED`, orden por `id`, sin offset.
- Transacciones cortas: claim + update masivo `WHERE id IN (...)` + inserci?n outbox en la misma transacci?n.
- `lock_token` UUID por lote, `locked_at`, `status=processing`, `attempts++`; fencing por `lock_token`/estado en recovery.
- `invoices:seed-test --count=... --chunk=...` para inserci?n masiva por lotes.
- Recovery por lock expirado conservador; sin FastAPI/Redis/firma externa/publicaci?n en Etapa 2.

#### Etapa 3a ? Servicio de firma FastAPI
- Servicio independiente `services/signing` (FastAPI + SQLAlchemy async/asyncmy), integrado en Docker Compose; MySQL/Redis en redes internas, sin publicaci?n externa.
- Endpoint `POST /api/v1/sign-invoice`: idempotencia por `invoice_id` con `UNIQUE(invoice_id)` y `UNIQUE(idempotency_key)`, claim at?mico en DB, singleflight en memoria por instancia como optimizaci?n.
- MySQL como autoridad cross-proceso; no transacci?n abierta durante llamada al proveedor simulado.
- Contrato: `completed` 200; `processing`/reconciliaci?n en curso 202; misma factura + distinta `idempotency_key` 409 `idempotency_key_mismatch`.
- Proveedor simulado con latencia/fallos controlados; no se afirma exactly-once externo sin soporte real del proveedor.

#### Etapa 3b ? Lease/fencing, consulta de estado y recuperaci?n conservadora
- Migraci?n Laravel **aditiva** creada y revisada: `2026_12_03_000001_add_lease_and_recovery_fields_to_invoice_signature_requests_table.php`. **No ejecutada**.
- Campos de lease/fencing/estado proveedor en `invoice_signature_requests`; tabla `invoice_signature_attempts` con `UNIQUE(invoice_signature_request_id, attempt_no)`.
- Claim con `lock_token` UUID, `lock_owner`, `lease_expires_at`; renovaci?n de lease; escrituras finales/dispatched con fencing (`lock_token + status=processing + lease vigente`).
- `GET /api/v1/sign-invoice/{invoice_id}`: solo lectura/consulta MySQL, sin iniciar firma ni mutar estado.
- Recuperaci?n conservadora: auto-reclamo solo `provider_request_state=not_sent` cuando aplica; `dispatched/provider_accepted/response_received/unknown` vencidos -> `reconciliation_required`, sin auto-dispatch.
- Dispatch persistido antes de llamar proveedor; misma `provider_idempotency_key` por operaci?n l?gica.
- Backfill conservador en migraci?n: `processing` legado -> `reconciliation_required/unknown`; `completed` confirmado solo con evidencia fuerte (`provider_response.signature` string no vac?o y `provider_response.status='signed'`); `completed` sin evidencia fuerte -> `unknown`; `provider_response` preservado.

### 6.2 Resultados de pruebas

| Suite | Resultado |
|---|---:|
| FastAPI (`invoice_processing_test`, `pytest -q`) | **22 passed** |
| Laravel (`php artisan test`) | **27 passed, 132 assertions** |
| **Total** | **49 pruebas** |

Comandos ejecutados:

```bash
docker compose exec -T signing sh -c "cd /app && PYTHONPATH=/app DB_NAME=invoice_processing_test python -m pytest -q"
docker compose exec -T -w /var/www/html app php artisan test
```

### 6.3 Garant?as verificadas

| Garant?a | Evidencia |
|---|---|
| **Claim at?mico** | Claim SQL condicional con `FOR UPDATE SKIP LOCKED`/update at?mico; prueba de competencia de claims solo permite un ganador; concurrencia sin duplicados. |
| **Lease y fencing** | `lock_token`/`lease_expires_at` validados en renew/dispatch/final write; token anterior no puede renovar ni escribir final; lease expirado rechazado para renew/final write. |
| **Recuperaci?n conservadora** | `not_sent` vencido recuperable; `dispatched/uncertain` vencido va a `reconciliation_required` sin invocar proveedor; post-dispatch incierto no se auto-reintenta. |
| **Idempotencia** | Misma factura + misma key reutiliza resultado persistido; misma factura + distinta key devuelve `409 idempotency_key_mismatch`; 5 requests concurrentes misma key = 1 operaci?n l?gica/1 intento. |
| **Historial de intentos con UNIQUE** | `invoice_signature_attempts` con `UNIQUE(invoice_signature_request_id, attempt_no)`; prueba de no duplicados y prueba de enforcement real de `IntegrityError` en MySQL. |
| **Consulta de estado sin efectos secundarios** | `GET /sign-invoice/{invoice_id}` cubierto para todos los estados relevantes; no muta DB ni inicia firma/dispatch. |
| **Backfill conservador** | Pruebas sobre tablas auxiliares aisladas en `invoice_processing_test` validan clasificaci?n: processing legado, completed evidencia fuerte, completed sin evidencia fuerte/NULL/campos inv?lidos, preservaci?n de `provider_response`, estados no afectados intactos. |

### 6.4 Riesgos residuales

- **Aserci?n de estado final en crash pre-dispatch**: la prueba de crash pre-dispatch acepta `failed/not_sent` o `processing/not_sent` (seguro solo si no hubo dispatch y `provider_request_state=not_sent`). El comportamiento esperado es `failed/not_sent`; el branch amplio evita falso negativo por carrera, pero podr?a ocultar regresiones si no se mantiene la invariante de no-dispatch.
- **SQL equivalente frente a Query Builder literal en backfill**: el caso `completed` confirmado usa el SQL raw exacto extra?do de la migraci?n (con reemplazo de nombre de tabla); los casos processing/unknown usan SQL equivalente validado por guards de texto contra la migraci?n. Riesgo bajo de drift sem?ntico; no sustituye ejecuci?n de migraci?n Laravel en DB ef?mera.
- **Migraci?n todav?a no ejecutada**: la migraci?n Etapa 3b est? creada/revisada/lint OK, pero **no fue ejecutada** en ning?n entorno por esta validaci?n. Se requiere autorizaci?n y ejecuci?n controlada en entorno aislado antes de uso productivo.

### 6.5 Pendientes

- **Validaci?n de carga exacta 250k con `php -d memory_limit=32M`**: falta benchmark end-to-end solicitado (seed 250k, dispatch concurrente 3 procesos, verificaci?n sin duplicados/pending/residuales).
- **Ejecuci?n autorizada de la migraci?n Etapa 3b en entorno aislado**: aplicar solo con autorizaci?n expl?cita; verificar esquema, backfill y rollback plan; no usar `migrate:fresh`, `truncate` ni borrados masivos.
- **Redis Streams y workers**: todav?a no iniciados; fuera del alcance cerrado de Etapa 3b.
