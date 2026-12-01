<?php

declare(strict_types=1);

namespace App\Services\Invoices;

use App\Exceptions\Invoices\InvoiceValidationException;
use App\Models\Invoice;
use App\Repositories\Contracts\InvoiceRepositoryInterface;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Str;

final class InvoiceDispatchService
{
    public function __construct(
        private readonly InvoiceRepositoryInterface $repository,
    ) {
        //
    }

    /**
     * Prepara un lote: bloquea cada factura, cambia su estado y escribe el outbox.
     * No llama a ningún servicio externo: eso se implementará en la siguiente etapa.
     */
    public function dispatchBatch(?int $batchSize = null): int
    {
        $size = $batchSize ?? (int) config('invoices.dispatch.batch_size', 500);

        if ($size < 1) {
            throw InvoiceValidationException::invalidBatchSize($size);
        }

        $dispatched = 0;

        DB::transaction(function () use ($size, &$dispatched): void {
            foreach ($this->repository->pendingIdsForDispatch($size) as $invoiceId) {
                $invoice = $this->repository->findForUpdate($invoiceId);

                if ($invoice === null || $invoice->status !== Invoice::STATUS_PENDING) {
                    continue;
                }

                $this->repository->markAsDispatched($invoice, (string) Str::uuid());
                $dispatched++;
            }
        }, (int) config('invoices.dispatch.transaction_attempts', 3));

        return $dispatched;
    }
}
