# Evidencias y reportes técnicos

Este directorio contiene evidencias complementarias del informe técnico principal [`README.md`](../../README.md).

## Estructura

- `logs/`: logs completos de consola por prueba. Cada archivo debe incluir fecha, comando, entorno, base de datos utilizada, resultado y código de salida. **No se inventan logs ni se reconstruyen salidas no capturadas.**
- `results/`: resultados estructurados, resúmenes verificables y planes de ejecución.

## Estado de evidencias (Etapa 1)

| Evidencia | Archivo | Estado | Fuente |
|---|---|---:|---|
| Métricas verificadas / faltantes | `results/metricas-verificadas.md` | Disponible | Auditoría de repositorio y comandos de entorno (2026-12-02) |
| Plan de ejecución de pruebas | `results/plan-ejecucion-pruebas.md` | Disponible (pendiente autorización de ejecución) | Definido en Etapa 1 |
| Smoke test 2k | `logs/smoke-2000.log` | Pendiente captura raw | Resultado documentado previamente en `RESULTADOS_ARQUITECTURA.md` |
| Concurrencia 1200/3 procesos | `logs/concurrency-1200-3proc.log` | Pendiente captura raw | Resultado documentado previamente en `RESULTADOS_ARQUITECTURA.md` |
| Recovery | `logs/recovery.log` | Pendiente captura raw | Cobertura automatizada existente; ejecución dedicada pendiente |
| Suite FastAPI completa | `logs/fastapi-suite.log` | Pendiente captura raw | Resultado documentado previamente en `RESULTADOS_ARQUITECTURA.md` |
| Suite Laravel completa | `logs/laravel-suite.log` | Pendiente captura raw | Resultado documentado previamente en `RESULTADOS_ARQUITECTURA.md` |
| Carga 250k | `logs/load-250k.log` | Pendiente planificación autorizada y ejecución | No ejecutada |

## Convención para logs futuros

Cada log capturado debe comenzar con un encabezado:

```text
# Prueba: <nombre>
# Fecha: <ISO-8601>
# Entorno: <local/docker>
# Base de datos: <invoice_processing_test | N/A>
# Comando: <comando exacto>
# Resultado: <PASS/FAIL>
# Exit code: <n>
```

La salida de consola se incluye debajo del encabezado sin modificar.
