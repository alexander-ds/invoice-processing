# Invoice Processing — entorno y estructura interna (Etapa 2)

Este repositorio contiene el **entorno Docker reproducible** y la **estructura interna
de Laravel** sobre la que se implementará el procesamiento masivo de 250.000 facturas
electrónicas.

**Todavía no hay integración con FastAPI, Redis Streams ni llamadas a un proveedor
externo.** El comando `invoices:dispatch` solo prepara el lote y escribe el outbox
dentro de una transacción; es la base para la etapa siguiente.

## Decisiones técnicas

| Componente | Versión fijada | Decisión |
| --- | --- | --- |
| Laravel | 13.11 (skeleton) / framework 13.44.1 | Rama estable actual; requiere PHP >= 8.3. |
| PHP | 8.4.14 (FPM, Debian Bookworm) | Las dependencias resueltas por Composer exigen >= 8.4.1; se fija esa versión y se refleja en `config.platform.php`. Imagen base del espejo público oficial `public.ecr.aws/docker/library/php` por un límite temporal de descarga de Docker Hub. |
| Composer | 2.8.12 | Copiado desde la imagen oficial con versión fijada. |
| MySQL | 8.4.4 | Persistencia en volumen `mysql_data`, sin puerto publicado. |
| Redis | 7.4.2-alpine3.21 | AOF + RDB en volumen `redis_data`, sin puerto publicado. |
| Nginx | 1.27.4-alpine | Único punto de entrada HTTP (puerto 8000). |

No se usa Laravel Sail: un Compose propio deja explícitas las redes, healthchecks y
los workers futuros. No se instalan PHP, Composer ni MySQL en el host. No se instala
Laravel Boost porque es innecesaria en esta etapa; se conservan `AGENTS.md`/`CLAUDE.md`.

Límites PHP de la imagen: `memory_limit=128M` global (**no se baja a 32M de forma
global**); FPM usa `max_execution_time=30` y `max_input_time=60` fijados en el pool,
mientras CLI/Artisan/workers tienen ejecución sin límite de tiempo. OPcache está
activo en FPM y desactivado en CLI; su memoria es compartida y no cuenta dentro de
`memory_limit`. El límite de 32 MB se aplicará al job específico con
`php -d memory_limit=32M artisan invoices:dispatch ...` cuando se implemente.

## Estructura del proyecto

```
.
├── Dockerfile                      # PHP-FPM 8.4.14 + extensiones + Composer
├── docker-compose.yml              # nginx, app, worker (perfil), mysql, redis
├── docker/
│   ├── nginx/default.conf          # vhost de Laravel
│   ├── php/php.ini                 # límites PHP, sección [cli] y OPcache
│   └── php/www.conf                # pool FPM (clear_env, concurrencia y límites)
├── .env.example                    # plantilla sin credenciales reales
├── .env.testing.example            # plantilla para la BD de pruebas
├── app/
│   ├── Console/Commands/
│   │   └── InvoicesDispatchCommand.php
│   ├── Exceptions/Invoices/        # InvoiceProcessingException + especializaciones
│   ├── Http/Controllers/HealthController.php
│   ├── Models/
│   │   ├── Invoice.php
│   │   ├── OutboxEvent.php
│   │   ├── FailedInvoice.php
│   │   └── User.php
│   ├── Providers/
│   │   ├── AppServiceProvider.php
│   │   └── InvoiceServiceProvider.php
│   ├── Repositories/
│   │   ├── Contracts/InvoiceRepositoryInterface.php
│   │   └── EloquentInvoiceRepository.php
│   └── Services/Invoices/
│       ├── InvoiceDispatchService.php
│       └── InvoiceRecoveryService.php
├── bootstrap/providers.php         # registro de InvoiceServiceProvider
├── config/invoices.php             # parámetros del dominio (lotes, reintentos, eventos)
├── database/
│   ├── factories/                  # InvoiceFactory, OutboxEventFactory, FailedInvoiceFactory
│   ├── migrations/                 # tablas del skeleton + invoices/outbox/failed
│   └── seeders/InvoiceSeeder.php   # dato de ejemplo local, no usado por tests
├── routes/web.php                  # GET /health
├── phpunit.xml                     # MySQL real, BD aislada invoice_processing_test
├── tests/Feature/Invoices/         # conexión MySQL, modelos y comando
└── storage/
```

### Redes y exposición

- `web`: `nginx` ↔ `app`. Es la única red con publicación de puerto (`HTTP_PORT`, 8000 por defecto).
- `data`: `app`/`worker` ↔ `mysql` + `redis`. Es `internal: true`: MySQL y Redis
  no publican puertos ni tienen salida externa.
- `mysql_data` y `redis_data` son volúmenes nombrados: sobreviven a `docker compose down`.

## Responsabilidad de cada componente

| Componente | Responsabilidad |
| --- | --- |
| `Invoice` | Entidad principal. Define estados (`pending`, `dispatched`, `failed`), casts de fecha/decimal/JSON, relaciones con outbox y fallos, y scopes de estado. |
| `OutboxEvent` | Evento transaccional. `event_id` único garantiza idempotencia al reintentar; `available_at` prepara publicación futura sin Redis Streams todavía. |
| `FailedInvoice` | Trazabilidad de errores por factura, con `context` JSON, intentos y `resolved_at` para marcar recuperación. |
| `InvoiceRepositoryInterface` | Contrato de persistencia. Aísla a los servicios de Eloquent y hace explícitas las operaciones concurrentes. |
| `EloquentInvoiceRepository` | Implementación. Usa `cursor()` para no cargar 250.000 filas, `lockForUpdate()` para excluir workers, actualizaciones condicionales por estado para detectar modificaciones concurrentes y `firstOrCreate` por `event_id`. **Sí está justificado**: concentra SQL sensible a concurrencia que, si se duplicara en los servicios, sería fácil de romper. |
| `InvoiceDispatchService` | Transacción explícita sobre un lote: bloquea cada factura, cambia a `dispatched` y escribe el evento outbox. No llama a nada externo. |
| `InvoiceRecoveryService` | Devuelve facturas fallidas a `pending` respetando `max_attempts`, cerrando los `FailedInvoice` no resueltos. Idempotente si ya está `pending`. |
| `InvoicesDispatchCommand` | Punto de entrada CLI (`invoices:dispatch`), con `--batch` y `--max-batches`, reporte por lote y códigos de salida. |
| `InvoiceServiceProvider` | Enlaza la interfaz del repositorio a su implementación (inyección de dependencias). |
| `app/Exceptions/Invoices/*` | Errores de dominio tipados: validación, despacho y recuperación. Permiten al comando distinguir fallos esperados de fallos técnicos. |
| `config/invoices.php` | Tamaños de lote, intentos de transacción, límite de memoria del futuro job y tipo de evento. Parámetros sin lógica. |
| Migraciones | Esquema con índices para el acceso por estado y por fecha: `(status, id)`, `(status, available_at)`, `(invoice_id, status)`, `external_id` único. |
| Factories / `InvoiceSeeder` | Datos de desarrollo local. Los tests usan `RefreshDatabase` y no consumen el seeder. |
| `tests/Feature/Invoices/*` | Pruebas sobre MySQL real: conexión y tablas, casts/scopes/unicidad, idempotencia del comando. |

## Cómo ejecutar Laravel

Desde la raíz del proyecto (Linux / WSL2):

```bash
cp .env.example .env
# Editar .env: MYSQL_ROOT_PASSWORD, DB_PASSWORD y APP_KEY

docker compose config
docker compose build
docker compose up -d

docker compose exec app php artisan key:generate   # si APP_KEY está vacío
docker compose exec app php artisan migrate --force

curl -fsS http://localhost:8000/health
```

Respuesta esperada:

```json
{"status":"ok","checks":{"database":"ok","redis":"ok"}}
```

Comandos de la aplicación:

```bash
docker compose exec app php artisan invoices:dispatch --batch=500 --max-batches=1
docker compose exec app php artisan tinker
docker compose exec app php artisan migrate:status
```

> El comando solo prepara el outbox. Para ejecutarlo con el límite de memoria del
> futuro job: `docker compose exec app php -d memory_limit=32M artisan invoices:dispatch`.

## Cómo ejecutar los tests

Los tests usan **MySQL real**, no SQLite en memoria. `phpunit.xml` fija
`DB_CONNECTION=mysql`, `DB_HOST=mysql`, `DB_PORT=3306` y
`DB_DATABASE=invoice_processing_test` tanto en `<env force="true">` como en
`<server>`. Hacen falta ambos canales: Compose inyecta `DB_*` en el proceso y PHP
las refleja en `$_SERVER`, y Laravel prioriza `$_SERVER` sobre `$_ENV`. Fijar sólo
`<env>` redirigía silenciosamente los tests a la BD de desarrollo.

Una sola vez, crear la base de pruebas y dar permisos:

```bash
ROOT_PASSWORD=$(docker compose exec -T mysql printenv MYSQL_ROOT_PASSWORD)
docker compose exec -T mysql mysql --no-defaults -uroot -p"$ROOT_PASSWORD" -e \
  "CREATE DATABASE IF NOT EXISTS invoice_processing_test CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci; \
   GRANT ALL PRIVILEGES ON invoice_processing_test.* TO 'invoice_user'@'%'; \
   FLUSH PRIVILEGES;"
```

Opcional, para comandos manuales con `--env=testing`:

```bash
cp .env.testing.example .env.testing   # ajustar contraseñas; ignorada por Git
```

Ejecutar:

```bash
docker compose exec -T app php artisan test
# o sólo las pruebas del dominio:
docker compose exec -T app php artisan test --testsuite=Feature --filter=Invoices
```

`RefreshDatabase` aplica las migraciones y revierte los datos after cada prueba,
por lo que la BD de desarrollo queda intacta. La prueba `MySqlConnectionTest`
comprueba explícitamente que `config('database.connections.mysql.database')` es
`invoice_processing_test`.

## Cómo acceder al contenedor

```bash
docker compose exec app sh                # shell interactivo en PHP-FPM
docker compose exec -T app sh             # sin TTY (scripts / CI)
docker compose exec -u www-data app sh    # con el usuario del pool FPM
docker compose exec mysql sh              # shell en MySQL
docker compose exec redis sh              # shell en Redis
docker compose ps                         # estado y healthchecks
docker compose logs -f app nginx          # logs
```

El código está montado en `/var/www/html` dentro de `app`. PHP, Composer y MySQL
**no existen en el host**: todo se ejecuta dentro de Compose.

```bash
docker compose --profile workers up -d worker   # worker (sin lógica de negocio aún)
docker compose restart                          # reinicio conservando datos
docker compose down -v                          # DESTRUCTIVO: elimina volúmenes
```

Si tu usuario de WSL/Linux no usa UID/GID 1000, ajusta `LOCAL_UID` y `LOCAL_GID`
en `.env` antes de construir/levantar.

## Variables de entorno

Todas se configuran en `.env` (copia de `.env.example`). Las credenciales de ejemplo
son marcadores de posición: **no hay secretos reales en el repositorio**.

- `DB_*`: conexión desde Laravel a MySQL (`DB_HOST=mysql` es el nombre del servicio).
- `MYSQL_ROOT_PASSWORD`: contraseña root usada por el contenedor y su healthcheck.
- `REDIS_*`: `REDIS_HOST=redis`, cliente `phpredis` (extensión instalada en la imagen).
- `SESSION_DRIVER`, `CACHE_STORE`, `QUEUE_CONNECTION`: `redis`.
- `HTTP_PORT`: puerto host mapeado a nginx.
- `LOCAL_UID`, `LOCAL_GID`: usuario que ejecuta PHP-FPM para escribir en el bind mount.
- `INVOICE_*`: parámetros de lotes, reintentos, memoria del job y eventos del outbox.

## Validación ejecutada

Comandos ejecutados desde la raíz del proyecto, con resultados reales:

| Verificación | Comando | Resultado |
| --- | --- | --- |
| Sintaxis de Compose | `docker compose config` | Válida: redes `web`/`data`, volúmenes, healthchecks y perfil `workers`. |
| Construcción | `docker compose build` | Imagen `invoice-processing/app:8.4.14-local` construida correctamente. |
| Arranque | `docker compose up -d` | `nginx`, `app`, `mysql` y `redis` levantados; los cuatro en `healthy`. |
| PHP / Composer | `php -v`, `composer --version` | PHP 8.4.14 con OPcache 8.4.14; Composer 2.8.12. |
| Extensiones | `php -m` | `PDO`, `pdo_mysql`, `redis`, `bcmath`, `zip`, `mbstring`, `dom`, `sodium`, OPcache, etc. |
| Requisitos | `composer check-platform-reqs --no-dev` | Todas las entradas `success`, `EXIT=0`. |
| Healthcheck HTTP | `curl -fsS http://localhost:8000/health` | `{"status":"ok","checks":{"database":"ok","redis":"ok"}}`. |
| Persistencia | Escritura de marca + `docker compose restart` + lectura | Redis y MySQL devolvieron la marca; `/health` siguió en `ok`. |
| Límite 32 MB | `php -d memory_limit=32M artisan list` | `EXIT=0`, sin errores de memoria. Pico real medido: ~26 MiB (sólo bootstrap + listado). |
| Comando registrado | `php artisan list` | `invoices:dispatch` aparece en el listado. |
| Comando end-to-end | `php artisan db:seed --class=InvoiceSeeder` + `php artisan invoices:dispatch --batch=10 --max-batches=1` | `Lote 1: 1 factura(s) preparada(s)`; la factura quedó `dispatched` y se creó 1 evento `pending` en MySQL real. Datos de prueba eliminados después. |
| Tests | `php artisan test` | **9 passed, 29 assertions** contra MySQL real, `EXIT=0`. |
| Aislamiento | `MySqlConnectionTest` + fila centinela + conteo en ambas BD | La prueba afirma `invoice_processing_test`; el centinela insertado en desarrollo sobrevivió intacto y la BD de pruebas quedó limpia. |

No se han ejecutado pruebas de estrés, caos ni concurrencia masiva: quedan para la
siguiente etapa.

## Estado pendiente (intencionalmente fuera de esta etapa)

- Procesamiento concurrente de las 250.000 facturas con el límite de 32 MB por job.
- Llamada al proveedor externo / microservicio FastAPI.
- Publicación real del outbox (Redis Streams u otro transporte).
- Estrategia completa de reintentos, circuit breaker y caos.
- Pruebas de carga con lotes representativos.

Esos temas se desarrollarán sobre esta base sin cambiar los contratos ya definidos.
