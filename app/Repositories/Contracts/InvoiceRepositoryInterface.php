<?php

declare(strict_types=1);

namespace App\Repositories\Contracts;

use App\Models\Invoice;
use Generator;

interface InvoiceRepositoryInterface
{
    /**
     * @return Generator<int, int>
     */
    public function pendingIds(int $batchSize): Generator;

    public function findForUpdate(int $invoiceId): ?Invoice;
}
