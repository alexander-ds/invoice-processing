<?php

declare(strict_types=1);

namespace Tests\Feature\Invoices;

use App\Models\Invoice;
use App\Services\Invoices\InvoiceRecoveryService;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Str;
use Tests\TestCase;

final class InvoiceRecoveryServiceTest extends TestCase
{
    use RefreshDatabase;

    public function test_recovers_only_expired_processing_invoices(): void
    {
        config()->set('invoices.recovery.lock_timeout_seconds', 60);

        $expired = Invoice::factory()->create([
            'status' => Invoice::STATUS_PROCESSING,
            'locked_at' => now()->subSeconds(120),
            'lock_token' => (string) Str::uuid(),
            'attempts' => 1,
        ]);
        $active = Invoice::factory()->create([
            'status' => Invoice::STATUS_PROCESSING,
            'locked_at' => now()->subSeconds(10),
            'lock_token' => (string) Str::uuid(),
            'attempts' => 1,
        ]);
        $signed = Invoice::factory()->create([
            'status' => Invoice::STATUS_SIGNED,
            'locked_at' => now()->subSeconds(120),
            'lock_token' => (string) Str::uuid(),
            'processed_at' => now(),
            'signed_at' => now(),
        ]);

        $service = app(InvoiceRecoveryService::class);
        $result = $service->recoverExpiredAll(100);

        $this->assertSame(1, $result['recovered']);

        $expired->refresh();
        $active->refresh();
        $signed->refresh();

        $this->assertSame(Invoice::STATUS_PENDING, $expired->status);
        $this->assertNull($expired->locked_at);
        $this->assertNull($expired->lock_token);
        $this->assertSame(Invoice::STATUS_PROCESSING, $active->status);
        $this->assertSame(Invoice::STATUS_SIGNED, $signed->status);
    }

    public function test_old_lock_token_cannot_modify_reclaimed_invoice(): void
    {
        $invoice = Invoice::factory()->create([
            'status' => Invoice::STATUS_PROCESSING,
            'locked_at' => now(),
            'lock_token' => 'old-token',
        ]);

        $invoice->update([
            'status' => Invoice::STATUS_PROCESSING,
            'lock_token' => 'new-token',
            'locked_at' => now(),
        ]);

        $service = app(InvoiceRecoveryService::class);
        $affected = $service->guardedUpdate($invoice->id, 'old-token', ['status' => Invoice::STATUS_SIGNED]);

        $this->assertSame(0, $affected);
        $this->assertSame(Invoice::STATUS_PROCESSING, $invoice->fresh()->status);
        $this->assertSame('new-token', $invoice->fresh()->lock_token);
    }
}
