<?php

declare(strict_types=1);

namespace App\Repositories;

use App\Exceptions\Invoices\InvoiceDispatchException;
use App\Exceptions\Invoices\InvoiceRecoveryException;
use App\Exceptions\Invoices\InvoiceValidationException;
use App\Models\FailedInvoice;
use App\Models\Invoice;
use App\Models\OutboxEvent;
use App\Repositories\Contracts\InvoiceRepositoryInterface;
use Generator;
use Illuminate\Support\Facades\DB;

final class EloquentInvoiceRepository implements InvoiceRepositoryInterface
{
    public function pendingIdsForDispatch(int $batchSize): Generator
    {
        if ($batchSize < 1) {
            throw InvoiceValidationException::invalidBatchSize($batchSize);
        }

        $rows = Invoice::query()
            ->select(['id'])
            ->where('status', Invoice::STATUS_PENDING)
            ->orderBy('id')
            ->limit($batchSize)
            ->cursor();

        foreach ($rows as $invoice) {
            yield $invoice->id;
        }
    }

    public function failedIdsForRecovery(int $batchSize): Generator
    {
        if ($batchSize < 1) {
            throw InvoiceValidationException::invalidBatchSize($batchSize);
        }

        $rows = Invoice::query()
            ->select(['id'])
            ->where('status', Invoice::STATUS_FAILED)
            ->orderBy('id')
            ->limit($batchSize)
            ->cursor();

        foreach ($rows as $invoice) {
            yield $invoice->id;
        }
    }

    public function findForUpdate(int $invoiceId): ?Invoice
    {
        return Invoice::query()
            ->whereKey($invoiceId)
            ->lockForUpdate()
            ->first();
    }

    public function markAsDispatched(Invoice $invoice, string $eventId): void
    {
        $updated = Invoice::query()
            ->whereKey($invoice->id)
            ->where('status', Invoice::STATUS_PENDING)
            ->update([
                'status' => Invoice::STATUS_DISPATCHED,
                'dispatched_at' => now(),
                'attempts' => DB::raw('attempts + 1'),
            ]);

        if ($updated !== 1) {
            throw InvoiceDispatchException::concurrentModification($invoice->id);
        }

        $invoice->status = Invoice::STATUS_DISPATCHED;
        $invoice->dispatched_at = now();
        $invoice->attempts++;

        // firstOrCreate por event_id: reintentar con el mismo id no duplica el evento.
        $invoice->outboxEvents()->firstOrCreate(
            ['event_id' => $eventId],
            [
                'event_type' => (string) config('invoices.outbox.event_type'),
                'payload' => [
                    'aggregate_type' => config('invoices.outbox.aggregate_type'),
                    'aggregate_id' => $invoice->external_id,
                    'invoice_id' => $invoice->id,
                    'attempt' => $invoice->attempts,
                ],
                'status' => OutboxEvent::STATUS_PENDING,
                'available_at' => now(),
            ],
        );
    }

    public function recordFailure(
        Invoice $invoice,
        string $errorClass,
        string $errorMessage,
    ): FailedInvoice {
        $failure = $invoice->failures()->create([
            'invoice_uuid' => $invoice->external_id,
            'error_class' => $errorClass,
            'error_message' => $errorMessage,
            'attempts' => $invoice->attempts,
            'context' => ['status' => $invoice->status],
            'failed_at' => now(),
        ]);

        $updated = Invoice::query()
            ->whereKey($invoice->id)
            ->where('status', Invoice::STATUS_DISPATCHED)
            ->update([
                'status' => Invoice::STATUS_FAILED,
                'last_error' => $errorMessage,
                'attempts' => DB::raw('attempts + 1'),
            ]);

        if ($updated !== 1) {
            throw InvoiceDispatchException::concurrentModification($invoice->id);
        }

        $invoice->status = Invoice::STATUS_FAILED;
        $invoice->last_error = $errorMessage;
        $invoice->attempts++;

        return $failure;
    }

    public function markForRecovery(Invoice $invoice): void
    {
        $updated = Invoice::query()
            ->whereKey($invoice->id)
            ->where('status', Invoice::STATUS_FAILED)
            ->update([
                'status' => Invoice::STATUS_PENDING,
                'last_error' => null,
            ]);

        if ($updated !== 1) {
            throw InvoiceRecoveryException::invalidState($invoice->id, $invoice->status);
        }

        $invoice->failures()->unresolved()->update(['resolved_at' => now()]);

        $invoice->status = Invoice::STATUS_PENDING;
        $invoice->last_error = null;
    }
}
