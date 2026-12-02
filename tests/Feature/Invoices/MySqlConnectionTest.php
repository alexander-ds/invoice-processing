<?php

declare(strict_types=1);

namespace Tests\Feature\Invoices;

use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Schema;
use Tests\TestCase;

final class MySqlConnectionTest extends TestCase
{
    use RefreshDatabase;

    public function test_mysql_is_active_and_invoice_tables_exist(): void
    {
        $this->assertSame('testing', app()->environment());
        $this->assertSame('mysql', config('database.default'));
        $this->assertSame('invoice_processing_test', config('database.connections.mysql.database'));

        $rows = DB::select('select 1 as ok');
        $this->assertCount(1, $rows);
        $this->assertSame(1, (int) $rows[0]->ok);

        foreach (['invoices', 'outbox_events', 'failed_invoices', 'invoice_signature_requests'] as $table) {
            $this->assertTrue(Schema::hasTable($table), sprintf('Falta la tabla %s', $table));
        }
    }
}
