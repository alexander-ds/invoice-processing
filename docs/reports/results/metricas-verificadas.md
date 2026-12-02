# Métricas verificadas y faltantes

Fecha de auditoría: 2026-12-02  
Commit de referencia: `392717591ed1eae7b08885de30ed95c66a6cc772` (`3927175`)  
Alcance: auditoría read-only de repositorio, configuración y comandos de entorno; sin ejecución de pruebas de carga/estrés en esta etapa.

## 1. Métricas verificadas directamente (consola / inspección)

| Categoría | Métrica | Valor | Fuente | Tipo |
|---|---|---|---|---|
| Host | Sistema operativo | Windows 10 Home Single Language 23H2 (10.0.22631.0) | PowerShell `OSVersion` / registro | Directo |
| Host | CPU | AMD Ryzen 7 6800H with Radeon Graphics, 8 cores, 16 logical processors | `Get-CimInstance Win32_Processor` | Directo |
| Host | RAM total | 16,388,005,888 bytes (~15.26 GiB) | `Get-CimInstance Win32_ComputerSystem` | Directo |
| Host | Modelo | ASUSTeK COMPUTER INC. ROG Strix G513RC_G513RC | `Get-CimInstance Win32_ComputerSystem` | Directo |
| WSL | WSL2 | Ubuntu Running v2; docker-desktop Running v2 | `wsl -l -v` | Directo |
| WSL | Kernel | `Linux ... 6.18.58.1-microsoft-standard-WSL2 #1 SMP PREEMPT_DYNAMIC ... x86_64` | `wsl -e uname -a` | Directo |
| Docker | Docker Engine | 29.1.3, build f52814d | `docker --version` | Directo |
| Docker | Docker Compose | v5.0.0-desktop.1 | `docker compose version` | Directo |
| App | PHP | 8.4.14 (cli, NTS, Zend OPcache v8.4.14) | `docker compose exec app php -v` | Directo |
| App | PHP memory_limit (ini) | 128M (`/usr/local/etc/php/php.ini`) | `docker compose exec app php -i` | Directo |
| App | Composer | 2.8.12 | `docker compose exec app composer --version` | Directo |
| App | Laravel Framework | 13.44.1 | `docker compose exec -w /var/www/html app php artisan --version` | Directo |
| Data | MySQL | 8.4.4 Community Server GPL | `docker compose exec mysql mysql --version` | Directo |
| Data | Redis | 7.4.2 | `docker compose exec redis redis-server --version` | Directo |
| Signing | Python | 3.12.8 | `docker compose exec signing python --version` | Directo |
| Infra | Compose servicios | nginx, app, worker(profile workers), mysql, redis, signing; redes `web`/`data` (`data` internal) | `docker-compose.yml` | Directo |
| Seguridad | Exposición MySQL/Redis | Sin puertos publicados en Compose | `docker-compose.yml` | Directo |
| Etapa 3b | Migración | Aditiva creada; **no ejecutada** | `database/migrations/2026_12_03_000001...php`, auditorías previas | Verificado por proceso |

## 2. Resultados documentados previamente (no reejecutados en Etapa 1)

| Prueba | Resultado reportado | Fuente | Estado |
|---|---|---|---|
| Smoke test 2,000 facturas | 2000 reclamadas, 4 lotes, 2000 eventos, 490.05 ms, pico 31,457,280 bytes (~30 MB), `php -d memory_limit=32M`, EXIT=0 | `RESULTADOS_ARQUITECTURA.md` §5.6.8 | Documentado previamente; log raw pendiente |
| Concurrencia 1,200 facturas / 3 procesos | 1200 procesadas, 0 pending, 1200 eventos outbox, 0 duplicados; `InvoiceConcurrencyTest` PASS (2 tests, 10 assertions) | `RESULTADOS_ARQUITECTURA.md` §5.6.4 | Documentado previamente; log raw pendiente |
| Recovery | Recupera solo expirados; token viejo no puede modificar invoice reclamada | `RESULTADOS_ARQUITECTURA.md` §5.6.3, `InvoiceRecoveryServiceTest` | Documentado previamente; log dedicado pendiente |
| Suite FastAPI (cierre Etapa 3b) | 22 passed | `RESULTADOS_ARQUITECTURA.md` §6.2 | Documentado previamente; log raw pendiente |
| Suite Laravel (cierre Etapa 3b) | 27 passed, 132 assertions | `RESULTADOS_ARQUITECTURA.md` §6.2 | Documentado previamente; log raw pendiente |
| Total cierre Etapa 3b | 49 pruebas | `RESULTADOS_ARQUITECTURA.md` §6.2 | Derivado de resultados documentados |

## 3. Métricas faltantes / pendientes

| Métrica | Motivo | Impacto | Acción propuesta |
|---|---|---|---|
| Carga exacta 250,000 facturas con `memory_limit=32M` | No ejecutada; requiere autorización explícita | No se puede certificar objetivo de escalado masivo | Planificar procedimiento aislado en `invoice_processing_test` y esperar autorización |
| Throughput sostenido 250k | Depende de carga 250k | Sin dato real de rendimiento a escala objetivo | Medir en corrida 250k |
| Latencia p50/p95/p99 por lote | No instrumentado/capturado | No se puede afirmar latencia de cola/tail | Capturar tiempos por lote en pruebas autorizadas |
| Pico memoria en 250k / multiproceso | Solo smoke 2k | Riesgo de exceder 32M en carga real | Medir `memory_get_peak_usage`/RSS por proceso |
| Integridad 250k (duplicados/pending/outbox) | No corrida | No certifica invariantes a escala objetivo | SQL de verificación post-corrida |
| Logs raw de suites y smoke | No persistidos como artefactos | README no puede mostrar consola completa capturada en Etapa 1 | Reejecutar en Etapa 2 con captura a `docs/reports/logs/` |
| Migración Etapa 3b aplicada | No ejecutada por restricción | No se puede afirmar comportamiento post-migración en DB real | Ejecución controlada en entorno aislado con autorización |
| Evidencia AWS real | No hay despliegue AWS | Runbook es solo referencia | Mantener como arquitectura propuesta/no probada |
