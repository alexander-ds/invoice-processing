# Plan de ejecución de pruebas (Etapa 2 - pendiente autorización)

Fecha de preparación: 2026-12-02  
Commit de referencia: `392717591ed1eae7b08885de30ed95c66a6cc772` (`3927175`)  
Estado: **NO EJECUTADO**. Este documento define comandos y verificaciones de seguridad para ejecutar solo tras autorización explícita.

## Reglas de seguridad (obligatorias)

- Usar **exclusivamente `invoice_processing_test`** para pruebas que interactúen con base de datos.
- No ejecutar `migrate:fresh`.
- No ejecutar `TRUNCATE` ni borrados masivos.
- No ejecutar la migración Etapa 3b.
- No tocar `invoice_processing`.
- No modificar código de producción ni pruebas durante la captura de evidencia, salvo autorización posterior.
- No crear commits ni hacer push.
- Capturar logs reales; no inventar ni reconstruir salidas.

## Verificaciones previas (antes de cualquier prueba)

```powershell
# 1) Estado git - solo lectura
git -c safe.directory='%(prefix)///wsl.localhost/Ubuntu/home/deiby/projects/invoice-processing' status --short
git -c safe.directory='%(prefix)///wsl.localhost/Ubuntu/home/deiby/projects/invoice-processing' rev-parse HEAD

# 2) Confirmar contenedores
docker compose ps

# 3) Confirmar que DB de pruebas existe (solo lectura)
docker compose exec -T mysql mysql -uroot -p"$env:MYSQL_ROOT_PASSWORD" -e "SHOW DATABASES LIKE 'invoice_processing_test';"

# 4) Confirmar nombre de DB en phpunit/app testing
docker compose exec -T -w /var/www/html app php artisan test --filter=MySqlConnectionTest
```

Verificación esperada: `MySqlConnectionTest` debe confirmar `invoice_processing_test`. Si apunta a `invoice_processing`, **abortar**.

## 1. Smoke test (2,000 facturas, 32M)

**Objetivo**: reproducir el smoke test documentado con logs raw.  
**DB**: `invoice_processing_test` (aislada por phpunit para tests; para comandos artisan se debe forzar entorno/DB de test o ejecutar dentro de contexto test seguro).  
**Riesgo**: inserta y despacha datos en DB objetivo; debe usarse solo test DB.

Comando propuesto (a ejecutar en contenedor app, contra test DB):

```powershell
# Preparación: limpiar solo datos de tablas de dominio en invoice_processing_test mediante DELETE acotado por prefijo de prueba o transacción de prueba.
# Alternativa segura preferida: ejecutar un test/command dedicado en entorno testing que use RefreshDatabase o limpieza acotada.
# Debido a la restricción de no TRUNCATE/borrados masivos, este smoke debe implementarse como ejecución controlada con prefijo SMOKE y DELETE WHERE invoice_number LIKE 'SMOKE-%' al finalizar, previa autorización.

docker compose exec -T -w /var/www/html app sh -lc `
  "DB_CONNECTION=mysql DB_HOST=mysql DB_PORT=3306 DB_DATABASE=invoice_processing_test DB_USERNAME=invoice_user DB_PASSWORD=\"$DB_PASSWORD\" APP_ENV=testing CACHE_STORE=array QUEUE_CONNECTION=sync SESSION_DRIVER=array php artisan invoices:seed-test --count=2000 --chunk=500 --prefix=SMOKE"
docker compose exec -T -w /var/www/html app sh -lc `
  "DB_CONNECTION=mysql DB_HOST=mysql DB_PORT=3306 DB_DATABASE=invoice_processing_test DB_USERNAME=invoice_user DB_PASSWORD=\"$DB_PASSWORD\" APP_ENV=testing CACHE_STORE=array QUEUE_CONNECTION=sync SESSION_DRIVER=array php -d memory_limit=32M artisan invoices:dispatch --batch=500 --max-batches=0"
```

**Verificaciones post-ejecución (SQL read-only, test DB):**
```sql
SELECT status, COUNT(*) FROM invoices WHERE invoice_number LIKE 'SMOKE-%' GROUP BY status;
SELECT COUNT(*) dup FROM (SELECT invoice_number, COUNT(*) c FROM invoices WHERE invoice_number LIKE 'SMOKE-%' GROUP BY invoice_number HAVING c>1) t;
SELECT COUNT(*) FROM outbox_events oe JOIN invoices i ON i.id=oe.aggregate_id WHERE i.invoice_number LIKE 'SMOKE-%';
SELECT COUNT(*) pending FROM invoices WHERE invoice_number LIKE 'SMOKE-%' AND status='pending';
```

**Limpieza acotada (requiere autorización específica, porque es borrado aunque limitado):**
```sql
DELETE oe FROM outbox_events oe JOIN invoices i ON i.id=oe.aggregate_id WHERE i.invoice_number LIKE 'SMOKE-%';
DELETE fi FROM failed_invoices fi JOIN invoices i ON i.id=fi.invoice_id WHERE i.invoice_number LIKE 'SMOKE-%';
DELETE isr FROM invoice_signature_requests isr JOIN invoices i ON i.id=isr.invoice_id WHERE i.invoice_number LIKE 'SMOKE-%';
DELETE FROM invoices WHERE invoice_number LIKE 'SMOKE-%';
```

> Nota: la limpieza usa `DELETE ... WHERE prefix` (acotado a prueba). No es TRUNCATE ni borrado masivo sin alcance. Pediré confirmación antes de ejecutarla.

## 2. Prueba de concurrencia (1,200 facturas, 3 procesos)

**Objetivo**: reproducir `InvoiceConcurrencyTest` o escenario equivalente con log raw.  
**DB**: `invoice_processing_test`.

Comando propuesto:

```powershell
docker compose exec -T -w /var/www/html app php artisan test --filter=InvoiceConcurrencyTest 2>&1 | Tee-Object -FilePath docs/reports/logs/concurrency-1200-3proc.log
```

**Verificaciones de seguridad:** el test usa `RefreshDatabase`/truncates internos del test case? Verificar antes: el test actual hace `truncate` en `setUp` sobre tablas de dominio. **Esto choca con la restricción “no TRUNCATE”**. Antes de ejecutar, debo obtener autorización para esta excepción o ajustar el test a cleanup acotado por prefijo. **No ejecutar hasta resolver esto.**

## 3. Prueba de recuperación

Comando propuesto:

```powershell
docker compose exec -T -w /var/www/html app php artisan test --filter=InvoiceRecoveryServiceTest 2>&1 | Tee-Object -FilePath docs/reports/logs/recovery.log
```

**Verificación de seguridad:** `InvoiceRecoveryServiceTest` usa `RefreshDatabase`. Misma consideración que arriba; requiere autorización o alternativa segura.

## 4. Suite completa FastAPI

**DB**: `invoice_processing_test`.

```powershell
docker compose exec -T signing sh -c "cd /app && PYTHONPATH=/app DB_NAME=invoice_processing_test python -m pytest -q" 2>&1 | Tee-Object -FilePath docs/reports/logs/fastapi-suite.log
```

**Verificación de seguridad:** confirmar `DB_NAME=invoice_processing_test`. Pytest usa fixtures; validar que no haga TRUNCATE/borrado masivo fuera de fixtures controladas. Revisar conftest antes de ejecutar.

## 5. Suite completa Laravel

```powershell
docker compose exec -T -w /var/www/html app php artisan test 2>&1 | Tee-Object -FilePath docs/reports/logs/laravel-suite.log
```

**Verificación de seguridad:** `phpunit.xml` apunta a `invoice_processing_test`; confirmar antes. Muchos tests usan `RefreshDatabase` (que hace truncate/migrate en test DB). **Esto puede chocar con “no TRUNCATE ni borrados masivos”**. Necesito confirmación explícita: ¿la restricción aplica a borrados masivos en datos preexistentes de negocio, o también a `RefreshDatabase`/truncate interno normal de PHPUnit en `invoice_processing_test`?

## 6. Carga 250,000 facturas (NO ejecutar sin autorización explícita)

### Objetivo
Demostrar procesamiento masivo con 250,000 facturas, 3 procesos concurrentes, `memory_limit=32M` por proceso PHP dispatch, lote 500, en `invoice_processing_test`.

### Estrategia propuesta

1. **Identificación**: prefijo único `LOAD250K-<runid>-` para `invoice_number`. `runid` corto (timestamp/uuid8). Todos los registros creados por la prueba quedan identificables.
2. **DB**: solo `invoice_processing_test`. Verificar antes con `SELECT DATABASE()` y config.
3. **Generación**: usar `invoices:seed-test --count=250000 --chunk=500 --prefix=LOAD250K-<runid>` (o inserción equivalente por lotes). Medir tiempo y uso disco.
4. **Dispatch**: 3 procesos PHP concurrentes, cada uno con:
   ```bash
   php -d memory_limit=32M artisan invoices:dispatch --batch=500 --max-batches=0
   ```
   Variables de entorno forzadas a `invoice_processing_test`.
5. **Métrica**: capturar tiempo total, facturas reclamadas/procesadas/eventos, exit codes, salida por proceso, pico memoria reportado.
6. **Verificación**: SQL read-only para duplicados, pending, outbox duplicado, estados residuales, conteos por estado.
7. **Limpieza acotada**: solo registros con prefijo `LOAD250K-<runid>`, en orden FK-safe, usando `DELETE ... WHERE invoice_number LIKE ...` por lotes pequeños. No TRUNCATE. No tocar datos sin prefijo.

### Estimaciones (a validar)

| Item | Estimación | Base |
|---|---:|---|
| Tiempo seed 250k | 2-8 min | Extrapolación no lineal; depende de IO MySQL Docker |
| Tiempo dispatch 3 proc | 1-5 min | Extrapolación desde 2k/490ms; muy incierta |
| Espacio disco DB | 150-500 MB | Filas invoices+outbox+índices; depende de tamaño JSON/índices |
| Espacio logs | <20 MB | Salidas de 3 procesos + seed |
| Pico memoria por proceso | <=32 MB objetivo | Ya observado ~30MB en 2k; requiere validación |

**Estas estimaciones son aproximadas, no garantías.**

### Verificaciones SQL (read-only)

```sql
-- Conteos por estado
SELECT status, COUNT(*) c FROM invoices WHERE invoice_number LIKE 'LOAD250K-<runid>-%' GROUP BY status;

-- Duplicados invoice_number
SELECT invoice_number, COUNT(*) c FROM invoices WHERE invoice_number LIKE 'LOAD250K-<runid>-%' GROUP BY invoice_number HAVING c>1;

-- Pending/residuales
SELECT COUNT(*) FROM invoices WHERE invoice_number LIKE 'LOAD250K-<runid>-%' AND status='pending';
SELECT COUNT(*) FROM invoices WHERE invoice_number LIKE 'LOAD250K-<runid>-%' AND status='processing';

-- Outbox por factura
SELECT COUNT(*) FROM outbox_events oe JOIN invoices i ON i.id=oe.aggregate_id WHERE i.invoice_number LIKE 'LOAD250K-<runid>-%';
SELECT oe.aggregate_id, COUNT(*) c FROM outbox_events oe JOIN invoices i ON i.id=oe.aggregate_id WHERE i.invoice_number LIKE 'LOAD250K-<runid>-%' GROUP BY oe.aggregate_id HAVING c>1;

-- event_uuid duplicados
SELECT event_uuid, COUNT(*) c FROM outbox_events oe JOIN invoices i ON i.id=oe.aggregate_id WHERE i.invoice_number LIKE 'LOAD250K-<runid>-%' GROUP BY event_uuid HAVING c>1;
```

### Bloqueos antes de ejecutar

- Confirmación explícita del usuario para ejecutar carga 250k.
- Confirmar política de cleanup acotado por prefijo (DELETE por lote) vs. restricción “no borrados masivos”.
- Confirmar ventana de tiempo y espacio en disco disponible.
- Capturar `docker system df` y tamaño de volumen MySQL antes/después.
