<?php

declare(strict_types=1);

namespace App\Repositories;

use App\Exceptions\Invoices\InvoiceValidationException;
use App\Models\Invoice;
use App\Repositories\Contracts\InvoiceRepositoryInterface;
use Generator;

final class EloquentInvoiceRepository implements InvoiceRepositoryInterface
{
    public function pendingIds(int $batchSize): Generator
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

    public function findForUpdate(int $invoiceId): ?Invoice
    {
        return Invoice::query()->whereKey($invoiceId)->lockForUpdate()->first();
    }
}
