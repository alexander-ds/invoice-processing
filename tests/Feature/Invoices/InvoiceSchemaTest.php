<?php

declare(strict_types=1);

namespace Tests\Feature\Invoices;

use App\Models\FailedInvoice;
use App\Models\Invoice;
use App\Models\InvoiceSignatureRequest;
use App\Models\OutboxEvent;
use Illuminate\Database\QueryException;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\DB;
use Tests\TestCase;

final class InvoiceSchemaTest extends TestCase
{
    use RefreshDatabase;

    public function test_invoice_number_is_unique(): void
    {
        Invoice::factory()->create(['invoice_number' => 'INV-UNIQUE-001']);

        $this->expectException(QueryException::class);

        Invoice::factory()->create(['invoice_number' => 'INV-UNIQUE-001']);
    }

    public function test_outbox_event_uuid_is_unique(): void
    {
        $uuid = '11111111-1111-4111-8111-111111111111';
        OutboxEvent::factory()->create(['event_uuid' => $uuid]);

        $this->expectException(QueryException::class);

        OutboxEvent::factory()->create(['event_uuid' => $uuid]);
    }

    public function test_failed_invoice_is_unique_per_invoice(): void
    {
        $invoice = Invoice::factory()->create();
        FailedInvoice::factory()->create(['invoice_id' => $invoice->id]);

        $this->expectException(QueryException::class);

        FailedInvoice::factory()->create(['invoice_id' => $invoice->id]);
    }

    public function test_signature_request_is_unique_per_invoice_and_idempotency_key(): void
    {
        $invoice = Invoice::factory()->create();
        $key = '22222222-2222-4222-8222-222222222222';

        InvoiceSignatureRequest::factory()->create([
            'invoice_id' => $invoice->id,
            'idempotency_key' => $key,
        ]);

        try {
            InvoiceSignatureRequest::factory()->create(['invoice_id' => $invoice->id]);
            $this->fail('Se esperaba violación de unicidad por invoice_id.');
        } catch (QueryException) {
            $this->addToAssertionCount(1);
        }

        $otherInvoice = Invoice::factory()->create();
        $this->expectException(QueryException::class);

        InvoiceSignatureRequest::factory()->create([
            'invoice_id' => $otherInvoice->id,
            'idempotency_key' => $key,
        ]);
    }

    public function test_foreign_keys_and_cascade_delete(): void
    {
        $invoice = Invoice::factory()->create();

        FailedInvoice::factory()->create(['invoice_id' => $invoice->id]);
        InvoiceSignatureRequest::factory()->create(['invoice_id' => $invoice->id]);
        OutboxEvent::factory()->create([
            'aggregate_type' => 'invoice',
            'aggregate_id' => $invoice->id,
        ]);

        $this->expectException(QueryException::class);
        FailedInvoice::factory()->create(['invoice_id' => 99999999]);
    }

    public function test_invoice_cascade_deletes_related_rows(): void
    {
        $invoice = Invoice::factory()->create();
        FailedInvoice::factory()->create(['invoice_id' => $invoice->id]);
        InvoiceSignatureRequest::factory()->create(['invoice_id' => $invoice->id]);

        $invoice->delete();

        $this->assertDatabaseMissing('failed_invoices', ['invoice_id' => $invoice->id]);
        $this->assertDatabaseMissing('invoice_signature_requests', ['invoice_id' => $invoice->id]);
    }

    public function test_required_indexes_exist(): void
    {
        $indexes = fn (string $table): array => collect(DB::select("SHOW INDEX FROM `{$table}`"))
            ->pluck('Key_name')
            ->unique()
            ->values()
            ->all();

        $this->assertContains('invoices_status_id_index', $indexes('invoices'));
        $this->assertContains('invoices_status_locked_at_index', $indexes('invoices'));
        $this->assertContains('outbox_events_published_at_available_at_index', $indexes('outbox_events'));
        $this->assertContains('failed_invoices_status_next_retry_at_index', $indexes('failed_invoices'));
    }
}
