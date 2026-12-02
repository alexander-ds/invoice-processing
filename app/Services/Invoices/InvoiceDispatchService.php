<?php

declare(strict_types=1);

namespace App\Services\Invoices;

use App\Exceptions\Invoices\InvoiceProcessingException;
use App\Exceptions\Invoices\InvoiceValidationException;
use App\Models\Invoice;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Str;

class InvoiceDispatchService
{
    /**
     * @return array{
     *     claimed: int,
     *     batches: int,
     *     events_inserted: int,
     *     elapsed_ms: float,
     *     peak_memory_bytes: int,
     *     empty_claim_retries: int
     * }
     */
    public function dispatchAll(?int $batchSize = null, int $maxBatches = 0): array
    {
        $size = $this->normalizeBatchSize($batchSize);
        $maxBatches = max(0, $maxBatches);
        $maxEmptyAttempts = max(1, (int) config('invoices.dispatch.empty_claim_max_attempts', 10));
        $backoffMs = max(1, (int) config('invoices.dispatch.empty_claim_backoff_ms', 50));
        $backoffMaxMs = max($backoffMs, (int) config('invoices.dispatch.empty_claim_backoff_max_ms', 1000));
        $startedAt = hrtime(true);
        $claimed = 0;
        $batches = 0;
        $eventsInserted = 0;
        $emptyClaimRetries = 0;
        $consecutiveEmpty = 0;

        do {
            $result = $this->dispatchBatch($size);

            if ($result['claimed'] === 0) {
                if (! $this->hasPendingInvoices()) {
                    break;
                }

                $consecutiveEmpty++;
                $emptyClaimRetries++;

                if ($consecutiveEmpty >= $maxEmptyAttempts) {
                    throw new InvoiceProcessingException(sprintf(
                        'Despacho detenido: %d intentos vacíos consecutivos con facturas pendientes por contención.',
                        $consecutiveEmpty
                    ));
                }

                $this->waitBeforeRetry($consecutiveEmpty, $backoffMs, $backoffMaxMs);

                continue;
            }

            $consecutiveEmpty = 0;
            $batches++;
            $claimed += $result['claimed'];
            $eventsInserted += $result['events_inserted'];

            if ($maxBatches > 0 && $batches >= $maxBatches) {
                break;
            }

            unset($result);
        } while (true);

        return [
            'claimed' => $claimed,
            'batches' => $batches,
            'events_inserted' => $eventsInserted,
            'elapsed_ms' => (hrtime(true) - $startedAt) / 1_000_000,
            'peak_memory_bytes' => memory_get_peak_usage(true),
            'empty_claim_retries' => $emptyClaimRetries,
        ];
    }

    /**
     * @return array{claimed: int, events_inserted: int, lock_token: ?string}
     */
    public function dispatchBatch(?int $batchSize = null): array
    {
        $size = $this->normalizeBatchSize($batchSize);
        $attempts = max(1, (int) config('invoices.dispatch.transaction_attempts', 3));

        return DB::transaction(function () use ($size): array {
            $rows = DB::select(
                'SELECT id, invoice_number FROM invoices WHERE status = ? ORDER BY id LIMIT ? FOR UPDATE SKIP LOCKED',
                [Invoice::STATUS_PENDING, $size]
            );

            if ($rows === []) {
                return ['claimed' => 0, 'events_inserted' => 0, 'lock_token' => null];
            }

            $now = now();
            $lockToken = (string) Str::uuid();
            $aggregateType = (string) config('invoices.outbox.aggregate_type', 'invoice');
            $eventType = (string) config('invoices.outbox.event_type', 'invoice.dispatched');
            $ids = [];
            $events = [];

            foreach ($rows as $row) {
                $id = (int) $row->id;
                $ids[] = $id;
                $events[] = [
                    'event_uuid' => (string) Str::uuid(),
                    'aggregate_type' => $aggregateType,
                    'aggregate_id' => $id,
                    'event_type' => $eventType,
                    'payload' => json_encode([
                        'invoice_id' => $id,
                        'invoice_number' => (string) $row->invoice_number,
                        'lock_token' => $lockToken,
                    ], JSON_THROW_ON_ERROR),
                    'available_at' => $now,
                    'published_at' => null,
                    'attempts' => 0,
                    'last_error' => null,
                    'created_at' => $now,
                    'updated_at' => $now,
                ];
            }

            $placeholders = implode(',', array_fill(0, count($ids), '?'));
            $updateBindings = array_merge(
                [Invoice::STATUS_PROCESSING, $now, $lockToken, $now, Invoice::STATUS_PENDING],
                $ids
            );

            $updated = DB::update(
                "UPDATE invoices
                 SET status = ?, locked_at = ?, lock_token = ?, attempts = attempts + 1, updated_at = ?
                 WHERE status = ? AND id IN ({$placeholders})",
                $updateBindings
            );

            if ($updated !== count($ids)) {
                throw new InvoiceProcessingException(sprintf(
                    'Reclamo parcial inesperado: esperadas %d, actualizadas %d.',
                    count($ids),
                    $updated
                ));
            }

            foreach (array_chunk($events, 500) as $chunk) {
                DB::table('outbox_events')->insert($chunk);
            }

            unset($rows, $events, $updateBindings);

            return [
                'claimed' => $updated,
                'events_inserted' => count($ids),
                'lock_token' => $lockToken,
            ];
        }, $attempts);
    }

    protected function hasPendingInvoices(): bool
    {
        return DB::table('invoices')
            ->where('status', Invoice::STATUS_PENDING)
            ->exists();
    }

    protected function waitBeforeRetry(int $consecutiveEmpty, int $baseMs, int $maxMs): void
    {
        $exponent = min($consecutiveEmpty - 1, 16);
        $delayMs = min($maxMs, $baseMs * (2 ** $exponent));
        $jitterMs = random_int(0, max(1, (int) ($delayMs / 4)));
        usleep((int) (($delayMs + $jitterMs) * 1000));
    }

    private function normalizeBatchSize(?int $batchSize): int
    {
        $size = $batchSize ?? (int) config('invoices.dispatch.batch_size', 500);

        if ($size < 1) {
            throw InvoiceValidationException::invalidBatchSize($size);
        }

        return $size;
    }
}
