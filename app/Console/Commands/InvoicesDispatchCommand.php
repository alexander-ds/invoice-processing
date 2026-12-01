<?php

declare(strict_types=1);

namespace App\Console\Commands;

use App\Exceptions\Invoices\InvoiceProcessingException;
use App\Services\Invoices\InvoiceDispatchService;
use Illuminate\Console\Command;

final class InvoicesDispatchCommand extends Command
{
    protected $signature = 'invoices:dispatch
                            {--batch= : Número de facturas por lote}
                            {--max-batches=1 : Máximo de lotes por ejecución; 0 = hasta agotar pendientes}';

    protected $description = 'Prepara facturas pendientes y publica eventos en el outbox (sin procesamiento externo).';

    public function handle(InvoiceDispatchService $service): int
    {
        $rawBatch = $this->option('batch');
        $batch = $rawBatch === null ? null : (int) $rawBatch;

        if ($batch !== null && $batch < 1) {
            $this->error('El tamaño de lote debe ser mayor que 0.');

            return self::FAILURE;
        }

        $maxBatches = max(0, (int) $this->option('max-batches'));
        $total = 0;
        $batches = 0;

        try {
            do {
                $processed = $service->dispatchBatch($batch);
                $batches++;
                $total += $processed;

                $this->line(sprintf('Lote %d: %d factura(s) preparada(s).', $batches, $processed));

                if ($processed === 0 || ($maxBatches > 0 && $batches >= $maxBatches)) {
                    break;
                }
            } while (true);
        } catch (InvoiceProcessingException $exception) {
            $this->error($exception->getMessage());

            return self::FAILURE;
        }

        $this->info(sprintf('Total preparado: %d factura(s) en %d lote(s).', $total, $batches));

        return self::SUCCESS;
    }
}
