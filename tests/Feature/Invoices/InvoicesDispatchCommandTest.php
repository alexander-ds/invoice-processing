<?php

declare(strict_types=1);

namespace Tests\Feature\Invoices;

use App\Models\Invoice;
use App\Models\OutboxEvent;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Tests\TestCase;

final class InvoicesDispatchCommandTest extends TestCase
{
    use RefreshDatabase;

    public function test_command_prepares_outbox_once_and_is_idempotent(): void
    {
        Invoice::factory()->count(2)->create();

        $this->artisan('invoices:dispatch', ['--max-batches' => 1])
            ->assertExitCode(0);

        $this->assertSame(2, Invoice::dispatched()->count());
        $this->assertSame(2, OutboxEvent::count());

        $this->artisan('invoices:dispatch', ['--max-batches' => 1])
            ->assertExitCode(0);

        $this->assertSame(0, Invoice::pending()->count());
        $this->assertSame(2, OutboxEvent::count());
    }
}
