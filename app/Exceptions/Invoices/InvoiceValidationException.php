<?php

declare(strict_types=1);

namespace App\Exceptions\Invoices;

final class InvoiceValidationException extends InvoiceProcessingException
{
    public static function invalidBatchSize(int $size): self
    {
        return new self(sprintf('El tamaño de lote debe ser mayor que 0; recibido %d.', $size));
    }

    public static function invalidStatus(string $status): self
    {
        return new self(sprintf('Estado de factura no válido: "%s".', $status));
    }
}
