<?php

declare(strict_types=1);

namespace App\Console\Commands;

use App\Exceptions\Invoices\InvoiceProcessingException;
use App\Services\Invoices\InvoiceDispatchService;
use Illuminate\Console\Command;
use Illuminate\Support\Facades\Log;
use Throwable;

final class InvoicesDispatchCommand extends Command
{
    protected $signature = 'invoices:dispatch
                            {--batch= : Número de facturas por lote}
                            {--max-batches=0 : Máximo de lotes por ejecución; 0 = hasta agotar pendientes}';

    protected $description = 'Reclama facturas pendientes y registra eventos en outbox usando SKIP LOCKED.';

    public function handle(InvoiceDispatchService $service): int
    {
        $rawBatch = $this->option('batch');
        $batch = $rawBatch === null ? null : (int) $rawBatch;

        if ($batch !== null && $batch < 1) {
            $this->error('El tamaño de lote debe ser mayor que 0.');

            return self::FAILURE;
        }

        $maxBatches = max(0, (int) $this->option('max-batches'));

        try {
            $result = $service->dispatchAll($batch, $maxBatches);
        } catch (InvoiceProcessingException $exception) {
            $context = [
                'exception' => $exception::class,
                'batch' => $batch,
                'max_batches' => $maxBatches,
                'message' => $exception->getMessage(),
            ];
            Log::error('invoices:dispatch failed', $context);
            $this->error(sprintf('[%s] %s', $exception::class, $exception->getMessage()));

            return self::FAILURE;
        } catch (Throwable $exception) {
            $context = [
                'exception' => $exception::class,
                'batch' => $batch,
                'max_batches' => $maxBatches,
                'message' => $exception->getMessage(),
                'file' => $exception->getFile(),
                'line' => $exception->getLine(),
            ];
            Log::error('invoices:dispatch unexpected failure', $context);
            $this->error(sprintf(
                '[%s] %s en %s:%d',
                $exception::class,
                $exception->getMessage(),
                $exception->getFile(),
                $exception->getLine()
            ));

            return self::FAILURE;
        }

        $this->line(sprintf('Facturas reclamadas: %d', $result['claimed']));
        $this->line(sprintf('Lotes procesados: %d', $result['batches']));
        $this->line(sprintf('Eventos insertados: %d', $result['events_inserted']));
        $this->line(sprintf('Reintentos por vacío: %d', $result['empty_claim_retries']));
        $this->line(sprintf('Tiempo total (ms): %.2f', $result['elapsed_ms']));
        $this->line(sprintf('Memoria pico (bytes): %d', $result['peak_memory_bytes']));

        $this->info(sprintf(
            'Despacho completado: %d factura(s) en %d lote(s).',
            $result['claimed'],
            $result['batches']
        ));

        return self::SUCCESS;
    }
}
