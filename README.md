# Informe Técnico — Procesamiento Masivo de Facturas

> **Portada**
> - **Proyecto:** Invoice Processing / Procesamiento masivo de facturas
> - **Autor:** Deiby Alexander Deaquíz Silva
> - **Fecha:** 2 de diciembre de 2026
> - **Fecha de actualización:** 2 de diciembre de 2026
> - **Versión del documento:** 1.0 (Etapa 1 — base verificable)
> - **Commit de referencia:** `392717591ed1eae7b08885de30ed95c66a6cc772` (`3927175`, rama `dev`, `origin/dev`)
> - **Estado:** Informe técnico en construcción controlada. Contiene evidencia verificable actual; métricas pendientes claramente identificadas.

---

## Índice

- [1. Resumen ejecutivo](#1-resumen-ejecutivo)
- [2. Objetivo y alcance](#2-objetivo-y-alcance)
- [3. Arquitectura y tecnologías](#3-arquitectura-y-tecnologías)
- [4. Entorno de ejecución y características de hardware](#4-entorno-de-ejecución-y-características-de-hardware)
- [5. Estrategia de procesamiento concurrente](#5-estrategia-de-procesamiento-concurrente)
- [6. Estrategia de integridad y recuperación](#6-estrategia-de-integridad-y-recuperación)
- [7. Resultados cuantitativos de pruebas](#7-resultados-cuantitativos-de-pruebas)
- [8. Logs reales de consola](#8-logs-reales-de-consola)
- [9. Análisis de throughput, latencia y memoria](#9-análisis-de-throughput-latencia-y-memoria)
- [10. Validación de duplicados, pendientes y eventos outbox](#10-validación-de-duplicados-pendientes-y-eventos-outbox)
- [11. Runbook operativo de AWS (arquitectura de referencia)](#11-runbook-operativo-de-aws-arquitectura-de-referencia)
- [12. Monitoreo, alarmas y respuesta a incidentes](#12-monitoreo-alarmas-y-respuesta-a-incidentes)
- [13. Estrategia de despliegue y rollback](#13-estrategia-de-despliegue-y-rollback)
- [14. Limitaciones y trabajo pendiente](#14-limitaciones-y-trabajo-pendiente)
- [15. Observaciones operativas](#15-observaciones-operativas)
- [Anexos](#anexos)

---

## 1. Resumen ejecutivo

Este informe consolida el estado técnico del sistema de procesamiento masivo de facturas, construido sobre Laravel/MySQL para despacho concurrente y FastAPI para firma idempotente con recuperación conservadora. El documento distingue evidencia **verificada directamente**, **documentada previamente** y **pendiente de captura/ejecución**.

| Área | Estado | Evidencia |
|---|---|---|
| Etapa 1 — Estructura DB | Completada | Migraciones, esquema, factories/tests; `RESULTADOS_ARQUITECTURA.md` |
| Etapa 2 — Procesamiento concurrente | Completada técnicamente | `SKIP LOCKED`, outbox transaccional, recovery, smoke 2k y concurrencia reportados |
| Etapa 3a — FastAPI firma | Completada técnicamente | Servicio signing, idempotencia DB, 409 mismatch, 202 processing |
| Etapa 3b — Lease/fencing/recovery conservador | Cierre técnico validado; migración no ejecutada | 22 pruebas FastAPI + 27/132 Laravel documentadas; migración aditiva pendiente |
| Carga 250,000 facturas (`memory_limit=32M`) | **Pendiente** | No ejecutada; requiere autorización de procedimiento |
| Redis Streams/workers | **No iniciado** | Fuera de alcance actual |
| AWS | **Propuesto, no desplegado** | Runbook de referencia en sección 11 |

**Resultados clave documentados previamente** (ver sección 7):
- Smoke test: 2,000 facturas, 4 lotes, 490.05 ms, pico 31,457,280 bytes (~30 MB), `php -d memory_limit=32M`, exit code 0.
- Concurrencia: 3 procesos, 1,200 facturas, sin duplicados ni pendientes según reporte.
- FastAPI: 22 pruebas aprobadas.
- Laravel: 27 pruebas aprobadas, 132 assertions.
- Total cierre Etapa 3b: 49 pruebas.

## 2. Objetivo y alcance

### Objetivo
Diseñar e implementar una solución capaz de procesar facturas de forma masiva y concurrente, con control de memoria, idempotencia, integridad transaccional y recuperación ante fallos, dejando trazabilidad técnica verificable.

### Alcance implementado
- Infraestructura local reproducible con Docker Compose.
- Modelo de datos y migraciones Laravel/MySQL para facturas, outbox, fallos y solicitudes de firma.
- Comando `invoices:dispatch` con claim por lotes, `FOR UPDATE SKIP LOCKED`, transacciones cortas, outbox transaccional y recuperación por lock expirado.
- Servicio FastAPI de firma simulada con idempotencia por `invoice_id`/`idempotency_key`, claim atómico, lease/fencing, consulta GET read-only y recuperación conservadora.
- Pruebas automatizadas Laravel y FastAPI sobre `invoice_processing_test` (resultados documentados).

### Fuera de alcance / pendiente
- Validación end-to-end de 250,000 facturas con `php -d memory_limit=32M` por proceso de dispatch.
- Ejecución de migración Etapa 3b en entorno autorizado.
- Redis Streams y workers de publicación/consumo.
- Despliegue y operación real en AWS.

## 3. Arquitectura y tecnologías

### 3.1 Componentes

| Componente | Tecnología | Responsabilidad | Estado |
|---|---|---|---|
| Nginx | 1.27.4-alpine | Punto de entrada HTTP local | Implementado local |
| App Laravel | PHP 8.4.14-fpm, Laravel 13.44.1 | Dispatch, dominio, comandos, recuperación, outbox | Implementado local |
| Signing | Python 3.12.8, FastAPI 0.115.6, SQLAlchemy async 2.0.36, asyncmy | Firma simulada, idempotencia, lease/fencing, reconciliación | Implementado local |
| MySQL | 8.4.4 | Autoridad transaccional de estado | Implementado local |
| Redis | 7.4.2-alpine | Infraestructura disponible (cache/colas futuras); no autoridad de idempotencia | Implementado local |
| Worker | Perfil Docker `workers` | Reservado para workers futuros | Definido, sin lógica de negocio |

### 3.2 Diagrama lógico

```mermaid
flowchart LR
  C[Cliente/CLI] --> N[Nginx]
  N --> A[Laravel App PHP-FPM]
  A -->|dispatch/claim SKIP LOCKED| M[(MySQL)]
  A -->|outbox transaccional| M
  A -->|cache/cola futura| R[(Redis)]
  S[FastAPI Signing] -->|idempotencia/lease/fencing| M
  S -->|infra disponible| R
  P[Proveedor simulado] -.latencia/fallos controlados.- S
  subgraph Red web
    N
    A
    S
  end
  subgraph Red data interna
    M
    R
  end
```

### 3.3 Flujo de procesamiento (Etapa 2)

1. `invoices:dispatch` selecciona facturas pendientes elegibles por lote.
2. Claim atómico con `SELECT ... FOR UPDATE SKIP LOCKED` y orden por `id`.
3. En la misma transacción corta: marca `processing`, asigna `lock_token`, incrementa `attempts`, inserta evento outbox.
4. Commit. No se mantiene transacción abierta durante operaciones externas.
5. Recovery recupera locks expirados con fencing por `lock_token` y estado.

### 3.4 Flujo de firma (Etapa 3a/3b)

1. `POST /api/v1/sign-invoice` recibe `invoice_id` e `idempotency_key` (opcional).
2. MySQL valida idempotencia: misma key devuelve estado persistido; distinta key para misma factura devuelve `409 idempotency_key_mismatch`.
3. Claim atómico con `lock_token`, `lease_expires_at`, `provider_request_state`.
4. Se persiste `dispatched` antes de llamar al proveedor simulado.
5. Respuesta final confirmada -> `completed`; incertidumbre post-dispatch -> `reconciliation_required/unknown`; sin auto-retry inseguro.
6. `GET /api/v1/sign-invoice/{invoice_id}` consulta estado sin efectos secundarios.

## 4. Entorno de ejecución y características de hardware

### 4.1 Hardware/host verificado

| Item | Valor | Fuente | Tipo |
|---|---|---|---|
| SO | Windows 10 Home Single Language 23H2 (10.0.22631.0) | PowerShell OSVersion/registro | Directo |
| CPU | AMD Ryzen 7 6800H with Radeon Graphics | `Get-CimInstance Win32_Processor` | Directo |
| Núcleos / hilos | 8 / 16 | `Get-CimInstance Win32_Processor` | Directo |
| RAM total | 16,388,005,888 bytes (~15.26 GiB) | `Get-CimInstance Win32_ComputerSystem` | Directo |
| Equipo | ASUSTeK COMPUTER INC. ROG Strix G513RC_G513RC | `Get-CimInstance Win32_ComputerSystem` | Directo |
| WSL2 | Ubuntu Running v2; docker-desktop Running v2 | `wsl -l -v` | Directo |
| Kernel WSL2 | 6.18.58.1-microsoft-standard-WSL2 | `wsl -e uname -a` | Directo |

### 4.2 Software verificado

| Componente | Versión | Fuente |
|---|---|---|
| Docker Engine | 29.1.3, build f52814d | `docker --version` |
| Docker Compose | v5.0.0-desktop.1 | `docker compose version` |
| PHP (contenedor app) | 8.4.14 CLI NTS, Zend OPcache v8.4.14 | `docker compose exec app php -v` |
| PHP `memory_limit` ini | 128M (`/usr/local/etc/php/php.ini`) | `php -i` |
| Composer | 2.8.12 | `composer --version` |
| Laravel Framework | 13.44.1 | `php artisan --version` |
| MySQL | 8.4.4 Community Server GPL | `mysql --version` |
| Redis | 7.4.2 | `redis-server --version` |
| Python signing | 3.12.8 | `python --version` |

### 4.3 Configuración Docker Compose relevante

| Servicio | Imagen/build | Exposición | Red | Nota |
|---|---|---|---|---|
| nginx | `nginx:1.27.4-alpine` | `8000:80` | web | Único puerto publicado |
| app | build `Dockerfile` (`invoice-processing/app:8.4.14-local`) | ninguna | web,data | PHP-FPM, `memory_limit=128M` ini; job dispatch usa `-d memory_limit=32M` |
| signing | build `services/signing/Dockerfile` | ninguna | web,data | FastAPI/uvicorn puerto interno 8001 |
| mysql | `mysql:8.4.4` | ninguna | data (internal) | Volumen `mysql_data`, healthcheck |
| redis | `redis:7.4.2-alpine3.21` | ninguna | data (internal) | AOF + RDB, volumen `redis_data` |
| worker | mismo build app | ninguna | data | Profile `workers`, sin lógica de negocio activa |

## 5. Estrategia de procesamiento concurrente

- **Claim atómico:** `SELECT ... FOR UPDATE SKIP LOCKED`, orden por `id`, sin offset.
- **Lotes configurables:** default 500 (`config/invoices.php`); `--max-batches=0` agota pendientes.
- **Transacciones cortas:** claim + update masivo `WHERE id IN (...)` + inserción outbox en la misma transacción.
- **Sin carga masiva en memoria:** procesamiento por lotes/cursor; diseño orientado a 32M por proceso dispatch.
- **Fencing de lote:** `lock_token` UUID por lote, `locked_at`, `status=processing`, `attempts++`.
- **Outbox transaccional:** `event_uuid` único; evita pérdida de evento entre estado y publicación futura.
- **Concurrencia real:** múltiples procesos `invoices:dispatch` sobre MySQL.
- **Backoff vacío:** reintentos con backoff exponencial+jitter cuando `SKIP LOCKED` no reclama pero hay pendientes.
- **Manejo de errores:** comando captura `Throwable`, loguea contexto y retorna fallo.

## 6. Estrategia de integridad y recuperación

### 6.1 Integridad Etapa 2
- Fencing por `lock_token` + `status=processing`.
- Recovery solo recupera locks expirados elegibles; no modifica facturas firmadas/finalizadas.
- Outbox idempotente por `event_uuid`.

### 6.2 Integridad Etapa 3b
- **Idempotencia:** `UNIQUE(invoice_id)`, `UNIQUE(idempotency_key)` en `invoice_signature_requests`.
- **Lease/fencing:** `lock_token`, `lock_owner`, `lease_expires_at`; escrituras validan token vigente, estado processing y lease no expirado.
- **Dispatch antes de proveedor:** persiste `dispatched` antes de la llamada externa.
- **Recuperación conservadora:** auto-reclaim solo `provider_request_state=not_sent`; estados inciertos/dispatched/unknown vencidos -> `reconciliation_required`.
- **No exactly-once externo:** no se afirma sin soporte real del proveedor.
- **Historial de intentos:** `invoice_signature_attempts` con `UNIQUE(invoice_signature_request_id, attempt_no)`.
- **Consulta segura:** `GET /sign-invoice/{invoice_id}` read-only, sin mutación ni disparo de firma.
- **Backfill conservador:** migración Etapa 3b clasifica processing legado y completed sin evidencia fuerte como conservadores; preserva `provider_response`. **Migración no ejecutada.**

## 7. Resultados cuantitativos de pruebas

> **Leyenda:** `Directo` = salida capturada en esta auditoría; `Documentado previamente` = resultado reportado en repositorio/ejecuciones previas, sin log raw capturado en Etapa 1; `Pendiente` = no ejecutado/capturado.

| Prueba | Tipo | Fecha/fuente | Entorno/DB | Resultado | Evidencia | Estado |
|---|---|---|---|---|---|---|
| Smoke 2,000 facturas, 32M | Smoke / rendimiento | 2026-12-02 reportado | Docker app, `memory_limit=32M`, DB reportada en documento | 2000 reclamadas, 4 lotes, 2000 eventos, 490.05 ms, pico 31,457,280 bytes, EXIT=0 | `RESULTADOS_ARQUITECTURA.md` §5.6.8 | Documentado previamente |
| Concurrencia 1,200 / 3 procesos | Estrés concurrencia | 2026-12-02 reportado | Docker app, MySQL real, `invoice_processing_test` por phpunit en test; comando concurrente según test | 1200 procesadas, 0 pending, 0 duplicados outbox; `InvoiceConcurrencyTest` 2 passed, 10 assertions | `RESULTADOS_ARQUITECTURA.md` §5.6.4, `tests/Feature/Invoices/InvoiceConcurrencyTest.php` | Documentado previamente |
| Recovery expirados/fencing | Automatizada | 2026-12-02 reportado | Laravel test, `RefreshDatabase` | Recupera expirados; token viejo no modifica | `RESULTADOS_ARQUITECTURA.md` §5.6.3, `InvoiceRecoveryServiceTest` | Documentado previamente |
| Suite Invoices Etapa 2 | Automatizada | Histórico Etapa 2 | MySQL test | 20 passed, 102 assertions | `RESULTADOS_ARQUITECTURA.md` §5.6.5 | Documentado previamente (histórico) |
| Suite Laravel completa Etapa 2 | Automatizada | Histórico Etapa 2 | MySQL test | 22 passed, 104 assertions | `RESULTADOS_ARQUITECTURA.md` §5.6.6 | Documentado previamente (histórico) |
| Suite FastAPI cierre Etapa 3b | Automatizada | 2026-12-02 reportado | `invoice_processing_test`, pytest | 22 passed | `RESULTADOS_ARQUITECTURA.md` §6.2 | Documentado previamente |
| Suite Laravel cierre Etapa 3b | Automatizada | 2026-12-02 reportado | `invoice_processing_test`, phpunit | 27 passed, 132 assertions | `RESULTADOS_ARQUITECTURA.md` §6.2 | Documentado previamente |
| Carga 250,000 facturas, 3 procesos, 32M | Estrés/capacidad | — | `invoice_processing_test` (propuesto) | — | `docs/reports/results/plan-ejecucion-pruebas.md` | **Pendiente autorización y ejecución** |

## 8. Logs reales de consola

Los logs completos deben almacenarse en `docs/reports/logs/` cuando se capturen. En Etapa 1 no se reejecutaron pruebas para capturar logs raw; se incluyen resultados documentados previamente y se marca lo pendiente.

### 8.1 Smoke test 2,000 facturas — **Documentado previamente**

- **Fuente:** `RESULTADOS_ARQUITECTURA.md` §5.6.8
- **Log raw:** pendiente en `docs/reports/logs/smoke-2000.log`
- **Comando reportado:**

```bash
docker compose exec -T -w /var/www/html app sh -lc 'php artisan invoices:seed-test --count=2000 --chunk=500 >/tmp/seed.txt && php -d memory_limit=32M artisan invoices:dispatch --batch=500 --max-batches=0'
```

- **Salida reportada:**

```text
Facturas reclamadas: 2000
Lotes procesados: 4
Eventos insertados: 2000
Tiempo total (ms): 490.05
Memoria pico (bytes): 31457280
Despacho completado: 2000 factura(s) en 4 lote(s).
EXIT=0
```

### 8.2 Concurrencia 1,200 / 3 procesos — **Documentado previamente**

- **Fuente:** `RESULTADOS_ARQUITECTURA.md` §5.6.4; test `InvoiceConcurrencyTest`.
- **Log raw:** pendiente en `docs/reports/logs/concurrency-1200-3proc.log`.
- **Resultado reportado:** PASS, 2 passed, 10 assertions; 1200 procesadas, 0 pending, 1200 eventos, 0 duplicados.

### 8.3 Recovery — **Pendiente captura dedicada**

- **Fuente:** `InvoiceRecoveryServiceTest` / `RESULTADOS_ARQUITECTURA.md` §5.6.3.
- **Log raw:** pendiente en `docs/reports/logs/recovery.log`.

### 8.4 Suite FastAPI — **Documentado previamente**

- **Fuente:** `RESULTADOS_ARQUITECTURA.md` §6.2.
- **Log raw:** pendiente en `docs/reports/logs/fastapi-suite.log`.
- **Comando reportado:**

```bash
docker compose exec -T signing sh -c "cd /app && PYTHONPATH=/app DB_NAME=invoice_processing_test python -m pytest -q"
```

- **Resultado reportado:** `22 passed`.

### 8.5 Suite Laravel — **Documentado previamente**

- **Fuente:** `RESULTADOS_ARQUITECTURA.md` §6.2.
- **Log raw:** pendiente en `docs/reports/logs/laravel-suite.log`.
- **Comando reportado:**

```bash
docker compose exec -T -w /var/www/html app php artisan test
```

- **Resultado reportado:** `27 passed, 132 assertions`.

## 9. Análisis de throughput, latencia y memoria

### 9.1 Datos disponibles (smoke 2k, documentado previamente)

| Métrica | Valor | Cálculo/nota |
|---|---:|---|
| Facturas | 2,000 | Reportado |
| Lotes | 4 | Batch 500 |
| Tiempo total | 490.05 ms | Reportado |
| Throughput bruto | ~4,081.22 facturas/s | `2000 / 0.49005` |
| Tiempo medio por lote | 122.51 ms | `490.05 / 4` |
| Tiempo medio por factura | 0.245 ms | `490.05 / 2000`, promedio simple |
| Memoria pico | 31,457,280 bytes (~30.0 MiB) | Reportado |
| Límite PHP proceso | 32 MB | `php -d memory_limit=32M` |
| Margen bajo límite | ~2 MiB | Aproximado |

### 9.2 Limitaciones del análisis

- No hay percentiles p50/p95/p99 de latencia por lote ni por factura.
- No hay corrida de 250,000 facturas; **no se extrapola linealmente** como garantía.
- No hay medición de concurrencia 3 procesos con 250k.
- No hay logs raw capturados en Etapa 1 para estas métricas; se mantienen como documentadas previamente.
- El throughput incluye el escenario específico del smoke; no representa carga sostenida con firma externa real, red, contención o I/O productivo.

## 10. Validación de duplicados, pendientes y eventos outbox

| Validación | Mecanismo | Resultado | Estado |
|---|---|---|---|
| Sin duplicados por procesamiento concurrente | `InvoiceConcurrencyTest` con 3 procesos, 1200 facturas | 0 duplicados, 0 pending, 1200 eventos | Documentado previamente |
| Outbox por factura | Conteo outbox vs facturas procesadas | 1 evento por factura en smoke/concurrencia reportados | Documentado previamente |
| `event_uuid` único | Restricción/índice + test | Sin duplicados reportados | Documentado previamente |
| Recovery no mueve firmadas | `InvoiceRecoveryServiceTest` | Firmadas no afectadas | Documentado previamente |
| Token viejo no modifica | `InvoiceRecoveryServiceTest` / signing fencing tests | Escritura rechazada | Documentado previamente |
| Idempotencia signing misma key | Pruebas FastAPI | Reutiliza estado persistido | Documentado previamente |
| Idempotencia signing key distinta | Pruebas FastAPI | `409 idempotency_key_mismatch` | Documentado previamente |
| GET signing sin side effects | Pruebas FastAPI | Sin mutación/disparo | Documentado previamente |

### Consultas SQL de verificación (para ejecuciones futuras autorizadas)

```sql
-- Duplicados por invoice_number en corrida identificada por prefijo
SELECT invoice_number, COUNT(*) c
FROM invoices
WHERE invoice_number LIKE 'PREFIX-%'
GROUP BY invoice_number
HAVING c > 1;

-- Pendientes/residuales
SELECT status, COUNT(*) c
FROM invoices
WHERE invoice_number LIKE 'PREFIX-%'
GROUP BY status;

-- Outbox duplicado por aggregate_id
SELECT oe.aggregate_id, COUNT(*) c
FROM outbox_events oe
JOIN invoices i ON i.id = oe.aggregate_id
WHERE i.invoice_number LIKE 'PREFIX-%'
GROUP BY oe.aggregate_id
HAVING c > 1;

-- event_uuid duplicado
SELECT oe.event_uuid, COUNT(*) c
FROM outbox_events oe
JOIN invoices i ON i.id = oe.aggregate_id
WHERE i.invoice_number LIKE 'PREFIX-%'
GROUP BY oe.event_uuid
HAVING c > 1;
```

## 11. Runbook operativo de AWS (arquitectura de referencia)

> **Aviso crítico:** Esta sección es una **arquitectura de referencia propuesta**. **No hay infraestructura AWS desplegada ni probada** en este repositorio. No se inventan nombres de cuenta, regiones, tamaños de instancia, ARNs ni configuraciones reales.

### 11.1 Matriz de estado

| Componente / procedimiento | Implementado local | Propuesto AWS | Desplegado/probado en AWS |
|---|:---:|:---:|:---:|
| Laravel dispatch + outbox + recovery | Sí | Sí (ECS Fargate) | No |
| FastAPI signing + idempotencia + fencing | Sí | Sí (ECS Fargate) | No |
| MySQL | Sí (Docker) | Sí (RDS MySQL) | No |
| Redis | Sí (Docker) | Sí (ElastiCache Redis) | No |
| Nginx/entrada HTTP | Sí | Sí (ALB + target groups) | No |
| Contenedores/imágenes | Sí (Dockerfiles) | Sí (ECR) | No |
| Secretos | `.env` local | Sí (Secrets Manager) | No |
| Observabilidad | Logs locales | Sí (CloudWatch Logs/Metrics/Alarms) | No |
| Red privada | Docker networks | Sí (VPC/subnets/SG/NAT/VPCE) | No |
| Redis Streams/workers | No | Opcional/futuro | No |

### 11.2 Arquitectura de referencia

- **ECR:** repositorios por imagen (`app`, `signing`, opcional `nginx` si se customiza).
- **ECS Fargate:** servicios separados para API Laravel, signing y futuros workers. Escalado horizontal por servicio.
- **ALB:** entrada HTTPS pública; enruta a Laravel; health checks `/health`. Signing puede ser interno (service discovery/ALB interno) según diseño.
- **RDS MySQL:** Multi-AZ para alta disponibilidad; backups automáticos, snapshots antes de migraciones; acceso solo desde subredes privadas/app SG.
- **ElastiCache Redis:** Multi-AZ/replicación según necesidad; no autoridad de idempotencia de negocio.
- **CloudWatch:** logs, métricas, dashboards, alarmas, eventos operativos.
- **Secrets Manager:** credenciales DB, Redis, claves app, secretos externos; rotación controlada.
- **VPC:** subredes públicas para ALB, privadas para ECS, privadas aisladas para datos; security groups de mínimo privilegio; NAT/VPCE según política.

### 11.3 Procedimientos operativos (propuestos)

#### Despliegue
1. Construir imagen inmutable con tag de commit/SHA.
2. Escanear dependencias/imágenes.
3. Push a ECR.
4. Actualizar task definition ECS con nueva imagen y variables/secretos.
5. Desplegar rolling/blue-green con health checks.
6. Validar `/health` Laravel y `/health` signing.
7. Monitorear errores 5xx, latencia, CPU/memoria, conexiones DB.

#### Migraciones controladas
1. **Nunca** `migrate:fresh` en entornos con datos.
2. Snapshot/backup RDS antes de migrar.
3. Ejecutar migración en staging aislado con dataset representativo.
4. Validar esquema, tiempos, locks y backfill.
5. Ejecutar en producción en ventana controlada; monitorear locks/tiempo.
6. Etapa 3b: requiere autorización explícita y plan de rollback/fix-forward.

#### Monitoreo
- ALB: 5xx, target response time, healthy hosts.
- ECS: CPU/memoria, task restarts, despliegues fallidos.
- RDS: CPU, conexiones, free storage, deadlocks, slow queries, replication lag.
- ElastiCache: memoria, evictions, conexiones, replication lag.
- App: facturas pending/processing/reconciliation_required, tasa de dispatch, errores de claim, outbox pendiente.

#### Escalamiento
- Escalar ECS horizontalmente por métricas; validar que DB no sea cuello de botella.
- Ajustar batch/concurrency con pruebas controladas.
- RDS: escalar verticalmente o ajustar pool/conexiones; considerar réplicas de lectura solo para cargas read-only compatibles.

#### Facturas atascadas
1. Consultar facturas `processing` con `locked_at/lease_expires_at` vencidos.
2. Revisar `lock_token`, `attempts`, `provider_request_state`.
3. Ejecutar recovery controlado; no forzar estados finales sin evidencia.
4. Verificar outbox e idempotencia antes de reprocesar.

#### Leases vencidos / reconciliación
1. `not_sent` vencido: recovery automático permitido según diseño.
2. `dispatched/unknown/response_received` incierto: mover/mantener en `reconciliation_required`.
3. Reconciliar con proveedor usando idempotency key/lookup externo; no redispatch automático.
4. Registrar evidencia de reconciliación.

#### Rollback de aplicación
1. Revertir ECS task definition a imagen anterior estable.
2. Confirmar health checks y métricas.
3. No revertir DB destructivamente; usar fix-forward o rollback SQL evaluado solo si fue probado.
4. Mantener compatibilidad backward de esquemas aditivos.

## 12. Monitoreo, alarmas y respuesta a incidentes

### 12.1 Métricas mínimas propuestas

| Dominio | Métrica | Umbral inicial sugerido | Acción |
|---|---|---|---|
| API/ALB | 5xx rate | >1% 5 min | Alerta alta, revisar despliegue/logs |
| ECS | Task restart count | >N en 10 min | Investigar OOM/config/secretos |
| RDS | CPU/conexiones | >80% sostenido | Escalar/evaluar consultas |
| RDS | Deadlocks/lock wait | tendencia anómala | Revisar contention, lotes, índices |
| Negocio | `invoices pending` envejecidas | crecimiento sostenido | Revisar dispatch/workers |
| Negocio | `processing` con lease vencido | >0 sostenido | Ejecutar recovery controlado |
| Signing | `reconciliation_required` | >0 | Abrir proceso de reconciliación |
| Outbox | eventos pendientes antiguos | crecimiento sostenido | Revisar publicador/worker futuro |

### 12.2 Respuesta a incidentes (playbook resumido)
- **Severidad 1:** pérdida de procesamiento o riesgo de inconsistencia. Congelar redispatch automático incierto, capturar evidencias, aplicar mitigación conservadora.
- **Severidad 2:** degradación de throughput/latencia. Escalar, ajustar lotes, revisar contención DB.
- **Severidad 3:** alertas preventivas. Crear ticket, analizar tendencia, ajustar umbrales.

## 13. Estrategia de despliegue y rollback

### Despliegue
- Imágenes inmutables por commit.
- Configuración por entorno; secretos en Secrets Manager.
- Migraciones aditivas y backward-compatible cuando sea posible.
- Despliegue progresivo con health checks y observabilidad.

### Rollback
- **Aplicación:** rollback rápido a task definition anterior.
- **Esquema:** evitar rollback destructivo; preferir fix-forward. Toda migración debe tener plan de contingencia.
- **Datos:** nunca borrar masivamente como mecanismo de rollback operativo.
- **Etapa 3b:** antes de ejecutar migración, validar en entorno aislado y documentar plan específico.

## 14. Limitaciones y trabajo pendiente

| Item | Estado | Detalle |
|---|---|---|
| Carga exacta 250,000 facturas | Pendiente | Objetivo crítico del reto; no validado aún. |
| Captura logs raw de smoke/concurrencia/suites | Pendiente | Existen resultados documentados; faltan artefactos raw en `docs/reports/logs/`. |
| Migración Etapa 3b | Pendiente | Creada y revisada, **no ejecutada**. Requiere autorización y entorno aislado. |
| Redis Streams/workers | No iniciado | Fuera del cierre técnico actual. |
| AWS real | No desplegado | Runbook es referencia; no hay evidencia de ejecución en AWS. |
| Riesgo residual Etapa 3b | Abierto | Aserción crash pre-dispatch amplia; backfill tests usan SQL equivalente en algunos casos; migración no aplicada. |

## 15. Observaciones operativas

### 15.1 Deadlock observado en log local (no evidencia de estrés controlado)

Se observó un evento `local.ERROR` en `storage/logs/laravel.log` con fecha 2026-12-02 08:06:11 relacionado con un deadlock MySQL (SQLSTATE 40001/1213) durante ejecución de `invoices:dispatch` en entorno local. 

**Contexto y límites de esta observación:**
- No forma parte de una prueba de estrés controlada documentada en esta etapa.
- No se incluye como métrica de rendimiento ni como resultado de las pruebas actuales.
- Se menciona solo como observación operativa para seguimiento: ante deadlocks, el sistema debe manejar reintentos controlados/idempotencia y capturar evidencia reproducible en pruebas autorizadas.
- No se incluyen datos sensibles ni payloads completos en este informe.

## Anexos

### A. Archivos de evidencia
- `RESULTADOS_ARQUITECTURA.md` — resultados técnicos históricos Etapa 1-3b.
- `docs/reports/README.md` — índice de evidencias.
- `docs/reports/results/metricas-verificadas.md` — métricas verificadas/faltantes.
- `docs/reports/results/plan-ejecucion-pruebas.md` — plan de Etapa 2 y carga 250k (pendiente autorización).
- `docs/reports/logs/` — destino de logs raw capturados en Etapa 2.

### B. Comandos de referencia (solo lectura / verificación)

```bash
# Estado git
git status --short
git log -1 --decorate --stat
git rev-parse HEAD

# Versiones
docker --version
docker compose version
docker compose exec app php -v
docker compose exec -w /var/www/html app php artisan --version
docker compose exec mysql mysql --version
docker compose exec redis redis-server --version
docker compose exec signing python --version
```

### C. Comandos de pruebas (pendientes de autorización de ejecución)

Ver `docs/reports/results/plan-ejecucion-pruebas.md`. No ejecutar sin autorización explícita. Restricciones: solo `invoice_processing_test`, no `migrate:fresh`, no `TRUNCATE`, no borrados masivos, no migración Etapa 3b, no tocar `invoice_processing`, no modificar código de producción/pruebas.
