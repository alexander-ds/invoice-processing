<?php

declare(strict_types=1);

namespace App\Services\Invoices;

use App\Exceptions\Invoices\InvoiceRecoveryException;
use App\Exceptions\Invoices\InvoiceValidationException;
use App\Models\Invoice;
use App\Repositories\Contracts\InvoiceRepositoryInterface;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Log;

final class InvoiceRecoveryService
{
    public function __construct(
        private readonly InvoiceRepositoryInterface $repository,
    ) {
        //
    }

    public function recover(int $invoiceId): void
    {
        DB::transaction(function () use ($invoiceId): void {
            $invoice = $this->repository->findForUpdate($invoiceId);

            if ($invoice === null) {
                throw InvoiceRecoveryException::notFound($invoiceId);
            }

            if ($invoice->status === Invoice::STATUS_PENDING) {
                return; // Idempotente: ya está lista para otro intento.
            }

            if ($invoice->status !== Invoice::STATUS_FAILED) {
                throw InvoiceRecoveryException::invalidState($invoiceId, $invoice->status);
            }

            $maxAttempts = (int) config('invoices.recovery.max_attempts', 5);

            if ($invoice->attempts >= $maxAttempts) {
                throw InvoiceRecoveryException::maxAttemptsReached($invoiceId, $invoice->attempts);
            }

            $this->repository->markForRecovery($invoice);
        }, (int) config('invoices.dispatch.transaction_attempts', 3));
    }

    public function recoverBatch(?int $batchSize = null): int
    {
        $size = $batchSize ?? (int) config('invoices.recovery.batch_size', 200);

        if ($size < 1) {
            throw InvoiceValidationException::invalidBatchSize($size);
        }

        $recovered = 0;

        foreach ($this->repository->failedIdsForRecovery($size) as $invoiceId) {
            try {
                $this->recover($invoiceId);
                $recovered++;
            } catch (InvoiceRecoveryException $exception) {
                // Otro worker pudo cambiar el estado o agotar los intentos: no se
                // aborta el lote completo, pero queda traza para diagnóstico.
                Log::warning('invoice.recovery.skipped', [
                    'invoice_id' => $invoiceId,
                    'reason' => $exception->getMessage(),
                ]);
            }
        }

        return $recovered;
    }
}
