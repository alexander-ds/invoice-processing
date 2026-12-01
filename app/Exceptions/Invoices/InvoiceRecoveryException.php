<?php

declare(strict_types=1);

namespace App\Exceptions\Invoices;

final class InvoiceRecoveryException extends InvoiceProcessingException
{
    public static function notFound(int $invoiceId): self
    {
        return new self(sprintf('No existe la factura %d para recuperar.', $invoiceId));
    }

    public static function invalidState(int $invoiceId, string $status): self
    {
        return new self(sprintf(
            'La factura %d no puede recuperarse desde el estado "%s".',
            $invoiceId,
            $status,
        ));
    }

    public static function maxAttemptsReached(int $invoiceId, int $attempts): self
    {
        return new self(sprintf(
            'La factura %d alcanzó el máximo de %d intentos de recuperación.',
            $invoiceId,
            $attempts,
        ));
    }
}
