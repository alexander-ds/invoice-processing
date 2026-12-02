<?php

declare(strict_types=1);

namespace Tests\Feature\Invoices;

use App\Models\FailedInvoice;
use App\Models\Invoice;
use App\Models\InvoiceSignatureRequest;
use App\Models\OutboxEvent;
use DateTimeInterface;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Tests\TestCase;

final class InvoiceModelTest extends TestCase
{
    use RefreshDatabase;

    public function test_invoice_persists_with_casts_and_relations(): void
    {
        $invoice = Invoice::factory()->create([
            'status' => Invoice::STATUS_PENDING,
            'locked_at' => now(),
        ]);

        $this->assertDatabaseHas('invoices', [
            'id' => $invoice->id,
            'invoice_number' => $invoice->invoice_number,
            'status' => Invoice::STATUS_PENDING,
        ]);

        $invoice->refresh();

        $this->assertInstanceOf(DateTimeInterface::class, $invoice->locked_at);
        $this->assertSame(0, $invoice->attempts);

        FailedInvoice::factory()->create(['invoice_id' => $invoice->id]);
        InvoiceSignatureRequest::factory()->create(['invoice_id' => $invoice->id]);
        OutboxEvent::factory()->create([
            'aggregate_type' => 'invoice',
            'aggregate_id' => $invoice->id,
        ]);

        $this->assertTrue($invoice->failedInvoice()->exists());
        $this->assertTrue($invoice->signatureRequest()->exists());
        $this->assertSame(1, $invoice->outboxEvents()->count());
    }
}
