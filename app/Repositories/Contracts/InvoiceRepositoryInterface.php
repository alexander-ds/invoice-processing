<?php

declare(strict_types=1);

namespace App\Repositories\Contracts;

use App\Models\FailedInvoice;
use App\Models\Invoice;
use Generator;

interface InvoiceRepositoryInterface
{
    /**
     * Ids de facturas pendientes, uno a uno, sin cargar una colección completa.
     *
     * @return Generator<int, int>
     */
    public function pendingIdsForDispatch(int $batchSize): Generator;

    /**
     * Ids de facturas en estado fallido susceptibles de recuperación.
     *
     * @return Generator<int, int>
     */
    public function failedIdsForRecovery(int $batchSize): Generator;

    public function findForUpdate(int $invoiceId): ?Invoice;

    public function markAsDispatched(Invoice $invoice, string $eventId): void;

    public function recordFailure(
        Invoice $invoice,
        string $errorClass,
        string $errorMessage,
    ): FailedInvoice;

    public function markForRecovery(Invoice $invoice): void;
}
