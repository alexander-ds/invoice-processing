<?php

declare(strict_types=1);

namespace Tests\Feature\Invoices;

use App\Models\Invoice;
use App\Models\OutboxEvent;
use App\Services\Invoices\InvoiceDispatchService;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Mockery;
use RuntimeException;
use Tests\TestCase;

final class InvoicesDispatchCommandTest extends TestCase
{
    use RefreshDatabase;

    public function test_command_claims_pending_invoices_and_reports_metrics(): void
    {
        Invoice::factory()->count(3)->create(['status' => Invoice::STATUS_PENDING]);

        $this->artisan('invoices:dispatch', ['--batch' => 10, '--max-batches' => 0])
            ->expectsOutputToContain('Facturas reclamadas: 3')
            ->expectsOutputToContain('Eventos insertados: 3')
            ->expectsOutputToContain('Reintentos por vacío: 0')
            ->assertExitCode(0);

        $this->assertSame(3, Invoice::query()->where('status', Invoice::STATUS_PROCESSING)->count());
        $this->assertSame(3, OutboxEvent::query()->count());
    }

    public function test_command_reports_unexpected_exceptions_and_returns_failure(): void
    {
        $mock = Mockery::mock(InvoiceDispatchService::class);
        $mock->shouldReceive('dispatchAll')
            ->once()
            ->andThrow(new RuntimeException('boom inesperado'));

        $this->app->instance(InvoiceDispatchService::class, $mock);

        $this->artisan('invoices:dispatch', ['--batch' => 10, '--max-batches' => 0])
            ->expectsOutputToContain('[RuntimeException] boom inesperado')
            ->assertExitCode(1);
    }
}
