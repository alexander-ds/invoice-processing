<?php

declare(strict_types=1);

namespace Tests\Feature\Invoices;

use App\Models\Invoice;
use DateTimeInterface;
use Illuminate\Database\QueryException;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Tests\TestCase;

final class InvoiceModelTest extends TestCase
{
    use RefreshDatabase;

    public function test_invoice_persists_with_casts_and_status_scopes(): void
    {
        $invoice = Invoice::factory()->create([
            'status' => Invoice::STATUS_PENDING,
        ]);

        $this->assertDatabaseHas('invoices', [
            'id' => $invoice->id,
            'external_id' => $invoice->external_id,
            'status' => Invoice::STATUS_PENDING,
        ]);

        $invoice->refresh();

        $this->assertInstanceOf(DateTimeInterface::class, $invoice->issued_at);
        $this->assertIsArray($invoice->payload);
        $this->assertSame('125.50', $invoice->total_amount);
        $this->assertTrue(Invoice::pending()->whereKey($invoice->id)->exists());

        $invoice->update([
            'status' => Invoice::STATUS_DISPATCHED,
            'dispatched_at' => now(),
        ]);

        $this->assertTrue(Invoice::dispatched()->whereKey($invoice->id)->exists());
        $this->assertFalse(Invoice::pending()->whereKey($invoice->id)->exists());
    }

    public function test_external_id_is_unique(): void
    {
        $externalId = '11111111-1111-4111-8111-111111111111';

        Invoice::factory()->create(['external_id' => $externalId]);

        $this->expectException(QueryException::class);

        Invoice::factory()->create(['external_id' => $externalId]);
    }
}
