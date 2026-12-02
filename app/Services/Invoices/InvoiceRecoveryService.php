<?php

declare(strict_types=1);

namespace App\Services\Invoices;

use App\Exceptions\Invoices\InvoiceRecoveryException;
use App\Exceptions\Invoices\InvoiceValidationException;
use App\Models\Invoice;
use Illuminate\Support\Facades\DB;

final class InvoiceRecoveryService
{
    /**
     * @return array{recovered: int, batches: int, elapsed_ms: float}
     */
    public function recoverExpiredAll(?int $batchSize = null, int $maxBatches = 0): array
    {
        $size = $this->normalizeBatchSize($batchSize);
        $maxBatches = max(0, $maxBatches);
        $startedAt = hrtime(true);
        $recovered = 0;
        $batches = 0;

        do {
            $count = $this->recoverExpiredBatch($size);
            $batches++;

            if ($count === 0) {
                break;
            }

            $recovered += $count;

            if ($maxBatches > 0 && $batches >= $maxBatches) {
                break;
            }
        } while (true);

        return [
            'recovered' => $recovered,
            'batches' => $batches,
            'elapsed_ms' => (hrtime(true) - $startedAt) / 1_000_000,
        ];
    }

    public function recoverExpiredBatch(?int $batchSize = null): int
    {
        $size = $this->normalizeBatchSize($batchSize);
        $timeout = max(1, (int) config('invoices.recovery.lock_timeout_seconds', 300));
        $cutoff = now()->subSeconds($timeout);

        return DB::transaction(function () use ($size, $cutoff): int {
            $rows = DB::select(
                'SELECT id, lock_token FROM invoices
                 WHERE status = ? AND locked_at IS NOT NULL AND locked_at <= ?
                 ORDER BY id LIMIT ? FOR UPDATE SKIP LOCKED',
                [Invoice::STATUS_PROCESSING, $cutoff, $size]
            );

            if ($rows === []) {
                return 0;
            }

            $ids = [];
            foreach ($rows as $row) {
                $ids[] = (int) $row->id;
            }

            $placeholders = implode(',', array_fill(0, count($ids), '?'));
            $bindings = array_merge(
                [Invoice::STATUS_PENDING, now(), Invoice::STATUS_PROCESSING, $cutoff],
                $ids
            );

            $updated = DB::update(
                "UPDATE invoices
                 SET status = ?, locked_at = NULL, lock_token = NULL, updated_at = ?
                 WHERE status = ? AND locked_at IS NOT NULL AND locked_at <= ? AND id IN ({$placeholders})",
                $bindings
            );

            unset($rows, $ids, $bindings);

            return $updated;
        }, max(1, (int) config('invoices.dispatch.transaction_attempts', 3)));
    }

    /**
     * Actualización segura con fencing por lock_token. Devuelve filas afectadas.
     * No modifica facturas que ya no estén en processing ni cuyo token haya cambiado.
     */
    public function guardedUpdate(int $invoiceId, string $lockToken, array $attributes): int
    {
        if ($lockToken === '') {
            throw InvoiceRecoveryException::invalidState($invoiceId, 'missing-lock-token');
        }

        $allowed = ['status', 'processed_at', 'signed_at', 'last_error', 'attempts'];
        $set = [];
        $bindings = [];

        foreach ($attributes as $key => $value) {
            if (! in_array($key, $allowed, true)) {
                throw new InvoiceValidationException(sprintf('Atributo no permitido en actualización protegida: %s', $key));
            }

            $set[] = "`{$key}` = ?";
            $bindings[] = $value;
        }

        if ($set === []) {
            return 0;
        }

        $set[] = '`updated_at` = ?';
        $bindings[] = now();
        $bindings[] = $invoiceId;
        $bindings[] = $lockToken;
        $bindings[] = Invoice::STATUS_PROCESSING;

        return DB::update(
            'UPDATE invoices SET '.implode(', ', $set).' WHERE id = ? AND lock_token = ? AND status = ?',
            $bindings
        );
    }

    private function normalizeBatchSize(?int $batchSize): int
    {
        $size = $batchSize ?? (int) config('invoices.recovery.batch_size', 200);

        if ($size < 1) {
            throw InvoiceValidationException::invalidBatchSize($size);
        }

        return $size;
    }
}
