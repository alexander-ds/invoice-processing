<?php

declare(strict_types=1);

namespace Tests\Feature\Invoices;

use App\Exceptions\Invoices\InvoiceRecoveryException;
use App\Models\FailedInvoice;
use App\Models\Invoice;
use App\Services\Invoices\InvoiceRecoveryService;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Tests\TestCase;

final class InvoiceRecoveryServiceTest extends TestCase
{
    use RefreshDatabase;

    public function test_recovers_failed_invoice_and_resolves_failure(): void
    {
        $invoice = Invoice::factory()->failed()->create(['attempts' => 1]);

        $failure = FailedInvoice::factory()->create([
            'invoice_id' => $invoice->id,
            'invoice_uuid' => $invoice->external_id,
        ]);

        $this->service()->recover($invoice->id);

        $this->assertSame(Invoice::STATUS_PENDING, $invoice->refresh()->status);
        $this->assertNull($invoice->last_error);
        $this->assertNotNull($failure->refresh()->resolved_at);
    }

    public function test_recovery_is_idempotent_when_invoice_is_already_pending(): void
    {
        $invoice = Invoice::factory()->create(['status' => Invoice::STATUS_PENDING]);

        $this->service()->recover($invoice->id);

        $this->assertSame(Invoice::STATUS_PENDING, $invoice->refresh()->status);
    }

    public function test_recovery_rejects_invoice_over_max_attempts(): void
    {
        $invoice = Invoice::factory()->failed()->create([
            'attempts' => (int) config('invoices.recovery.max_attempts', 5),
        ]);

        $this->expectException(InvoiceRecoveryException::class);

        $this->service()->recover($invoice->id);
    }

    private function service(): InvoiceRecoveryService
    {
        return $this->app->make(InvoiceRecoveryService::class);
    }
}
