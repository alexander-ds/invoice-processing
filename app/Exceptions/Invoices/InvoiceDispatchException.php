<?php

declare(strict_types=1);

namespace App\Exceptions\Invoices;

final class InvoiceDispatchException extends InvoiceProcessingException
{
    public static function notFound(int $invoiceId): self
    {
        return new self(sprintf('No existe la factura %d.', $invoiceId));
    }

    public static function concurrentModification(int $invoiceId): self
    {
        return new self(sprintf('La factura %d fue modificada por otro worker.', $invoiceId));
    }
}
