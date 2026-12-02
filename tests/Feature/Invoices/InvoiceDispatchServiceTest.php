<?php

declare(strict_types=1);

namespace Tests\Feature\Invoices;

use App\Exceptions\Invoices\InvoiceProcessingException;
use App\Models\Invoice;
use App\Models\OutboxEvent;
use App\Services\Invoices\InvoiceDispatchService;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Str;
use Tests\TestCase;

final class InvoiceDispatchServiceTest extends TestCase
{
    use RefreshDatabase;

    public function test_claims_pending_invoices_changes_status_and_creates_outbox(): void
    {
        $invoices = Invoice::factory()->count(5)->create(['status' => Invoice::STATUS_PENDING]);

        $service = app(InvoiceDispatchService::class);
        $result = $service->dispatchBatch(10);

        $this->assertSame(5, $result['claimed']);
        $this->assertSame(5, $result['events_inserted']);
        $this->assertNotNull($result['lock_token']);

        foreach ($invoices as $invoice) {
            $fresh = $invoice->fresh();
            $this->assertSame(Invoice::STATUS_PROCESSING, $fresh->status);
            $this->assertNotNull($fresh->locked_at);
            $this->assertSame($result['lock_token'], $fresh->lock_token);
            $this->assertSame(1, $fresh->attempts);
        }

        $this->assertSame(5, OutboxEvent::query()->count());
        $event = OutboxEvent::query()->first();
        $this->assertSame('invoice', $event->aggregate_type);
        $this->assertSame('invoice.dispatched', $event->event_type);
        $this->assertSame($result['lock_token'], $event->payload['lock_token']);
        $this->assertArrayHasKey('invoice_id', $event->payload);
        $this->assertArrayHasKey('invoice_number', $event->payload);
    }

    public function test_invoice_cannot_be_claimed_twice(): void
    {
        Invoice::factory()->count(3)->create(['status' => Invoice::STATUS_PENDING]);

        $service = app(InvoiceDispatchService::class);
        $first = $service->dispatchBatch(10);
        $second = $service->dispatchBatch(10);

        $this->assertSame(3, $first['claimed']);
        $this->assertSame(0, $second['claimed']);
        $this->assertSame(3, OutboxEvent::query()->count());
    }

    public function test_lock_token_identifies_owner(): void
    {
        Invoice::factory()->count(2)->create(['status' => Invoice::STATUS_PENDING]);

        $service = app(InvoiceDispatchService::class);
        $result = $service->dispatchBatch(10);

        $tokens = Invoice::query()->pluck('lock_token')->unique()->values()->all();
        $this->assertCount(1, $tokens);
        $this->assertSame($result['lock_token'], $tokens[0]);

        $eventTokens = OutboxEvent::query()->get()->pluck('payload.lock_token')->unique()->values()->all();
        $this->assertSame([$result['lock_token']], $eventTokens);
    }

    public function test_failed_transaction_leaves_no_partial_changes(): void
    {
        $invoices = Invoice::factory()->count(2)->create(['status' => Invoice::STATUS_PENDING]);

        $uuids = [
            'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', // lock_token
            'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', // event 1
            'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', // event 2 - colisiona con event 1
        ];
        Str::createUuidsUsingSequence($uuids);

        $service = app(InvoiceDispatchService::class);

        try {
            $service->dispatchBatch(10);
            $this->fail('Se esperaba excepción por colisión de event_uuid.');
        } catch (\Throwable) {
            // esperado
        } finally {
            Str::createUuidsNormally();
        }

        foreach ($invoices as $invoice) {
            $fresh = $invoice->fresh();
            $this->assertSame(Invoice::STATUS_PENDING, $fresh->status);
            $this->assertNull($fresh->locked_at);
            $this->assertNull($fresh->lock_token);
            $this->assertSame(0, $fresh->attempts);
        }

        $this->assertSame(0, OutboxEvent::query()->count());
    }

    public function test_events_are_not_duplicated_for_same_invoice(): void
    {
        Invoice::factory()->count(3)->create(['status' => Invoice::STATUS_PENDING]);

        $service = app(InvoiceDispatchService::class);
        $service->dispatchBatch(10);
        $service->dispatchBatch(10);

        $duplicates = DB::table('outbox_events')
            ->select('aggregate_id', DB::raw('count(*) as c'))
            ->groupBy('aggregate_id')
            ->havingRaw('count(*) > 1')
            ->count();

        $this->assertSame(0, $duplicates);
        $this->assertSame(3, OutboxEvent::query()->count());
    }

    public function test_dispatch_all_reports_metrics(): void
    {
        Invoice::factory()->count(12)->create(['status' => Invoice::STATUS_PENDING]);

        $service = app(InvoiceDispatchService::class);
        $result = $service->dispatchAll(5, 0);

        $this->assertSame(12, $result['claimed']);
        $this->assertSame(3, $result['batches']);
        $this->assertSame(12, $result['events_inserted']);
        $this->assertSame(0, $result['empty_claim_retries']);
        $this->assertGreaterThan(0, $result['elapsed_ms']);
        $this->assertGreaterThan(0, $result['peak_memory_bytes']);
    }

    public function test_dispatch_all_retries_when_claim_returns_empty_but_pending_exist(): void
    {
        config()->set('invoices.dispatch.empty_claim_max_attempts', 5);
        config()->set('invoices.dispatch.empty_claim_backoff_ms', 1);
        config()->set('invoices.dispatch.empty_claim_backoff_max_ms', 2);

        Invoice::factory()->count(3)->create(['status' => Invoice::STATUS_PENDING]);

        $service = new class extends InvoiceDispatchService
        {
            public int $emptyClaims = 0;

            public int $pendingChecks = 0;

            public function dispatchBatch(?int $batchSize = null): array
            {
                if ($this->emptyClaims < 2) {
                    $this->emptyClaims++;

                    return ['claimed' => 0, 'events_inserted' => 0, 'lock_token' => null];
                }

                return parent::dispatchBatch($batchSize);
            }

            protected function hasPendingInvoices(): bool
            {
                $this->pendingChecks++;

                return parent::hasPendingInvoices();
            }

            protected function waitBeforeRetry(int $consecutiveEmpty, int $baseMs, int $maxMs): void
            {
                // Sin sleep en prueba.
            }
        };

        $result = $service->dispatchAll(10, 0);

        $this->assertSame(3, $result['claimed']);
        $this->assertSame(1, $result['batches']);
        $this->assertSame(2, $result['empty_claim_retries']);
        $this->assertGreaterThanOrEqual(2, $service->pendingChecks);
        $this->assertSame(0, Invoice::query()->where('status', Invoice::STATUS_PENDING)->count());
    }

    public function test_dispatch_all_stops_when_no_pending_invoices(): void
    {
        $service = app(InvoiceDispatchService::class);
        $result = $service->dispatchAll(10, 0);

        $this->assertSame(0, $result['claimed']);
        $this->assertSame(0, $result['batches']);
        $this->assertSame(0, $result['events_inserted']);
        $this->assertSame(0, $result['empty_claim_retries']);
    }

    public function test_dispatch_all_throws_after_configured_empty_claim_limit(): void
    {
        config()->set('invoices.dispatch.empty_claim_max_attempts', 3);
        config()->set('invoices.dispatch.empty_claim_backoff_ms', 1);
        config()->set('invoices.dispatch.empty_claim_backoff_max_ms', 2);

        Invoice::factory()->count(2)->create(['status' => Invoice::STATUS_PENDING]);

        $service = new class extends InvoiceDispatchService
        {
            public int $calls = 0;

            public function dispatchBatch(?int $batchSize = null): array
            {
                $this->calls++;

                return ['claimed' => 0, 'events_inserted' => 0, 'lock_token' => null];
            }

            protected function hasPendingInvoices(): bool
            {
                return true;
            }

            protected function waitBeforeRetry(int $consecutiveEmpty, int $baseMs, int $maxMs): void
            {
                // Sin sleep en prueba.
            }
        };

        try {
            $service->dispatchAll(10, 0);
            $this->fail('Se esperaba InvoiceProcessingException por límite de vacíos consecutivos.');
        } catch (InvoiceProcessingException $exception) {
            $this->assertStringContainsString('intentos vacíos consecutivos', $exception->getMessage());
            $this->assertSame(3, $service->calls);
        }

        $this->assertSame(2, Invoice::query()->where('status', Invoice::STATUS_PENDING)->count());
        $this->assertSame(0, OutboxEvent::query()->count());
    }
}
