<?php

declare(strict_types=1);

namespace Tests\Feature\Invoices;

use App\Models\Invoice;
use App\Models\OutboxEvent;
use Illuminate\Support\Facades\Artisan;
use Illuminate\Support\Facades\DB;
use Symfony\Component\Process\Process;
use Tests\TestCase;

final class InvoiceConcurrencyTest extends TestCase
{
    protected function setUp(): void
    {
        parent::setUp();

        DB::statement('SET FOREIGN_KEY_CHECKS=0');
        foreach (['outbox_events', 'failed_invoices', 'invoice_signature_requests', 'invoices'] as $table) {
            DB::table($table)->truncate();
        }
        DB::statement('SET FOREIGN_KEY_CHECKS=1');
    }

    public function test_two_processes_do_not_claim_same_invoice(): void
    {
        $this->runConcurrentDispatch(total: 300, batch: 100, processes: 2);
    }

    public function test_three_processes_claim_all_invoices_without_duplicates(): void
    {
        $this->runConcurrentDispatch(total: 1200, batch: 100, processes: 3);
    }

    public function test_seed_command_inserts_requested_amount_without_duplicates(): void
    {
        $exit = Artisan::call('invoices:seed-test', ['--count' => 1000, '--chunk' => 200]);
        $output = Artisan::output();

        $this->assertSame(0, $exit);
        $this->assertStringContainsString('Insertadas realmente: 1000', $output);
        $this->assertSame(1000, Invoice::query()->count());
        $this->assertSame(1000, Invoice::query()->distinct()->count('invoice_number'));
    }

    private function runConcurrentDispatch(int $total, int $batch, int $processes): void
    {
        if (! function_exists('proc_open')) {
            $this->markTestSkipped('proc_open no disponible para prueba de concurrencia.');
        }

        $this->seedPendingInvoices($total, 'CONC');

        $db = (string) config('database.connections.mysql.database');
        $host = (string) config('database.connections.mysql.host');
        $port = (string) config('database.connections.mysql.port');
        $user = (string) config('database.connections.mysql.username');
        $pass = (string) config('database.connections.mysql.password');

        $cmd = sprintf(
            'DB_CONNECTION=mysql DB_HOST=%s DB_PORT=%s DB_DATABASE=%s DB_USERNAME=%s DB_PASSWORD=%s APP_ENV=testing CACHE_STORE=array QUEUE_CONNECTION=sync SESSION_DRIVER=array %s -d memory_limit=64M artisan invoices:dispatch --batch=%d --max-batches=0',
            escapeshellarg($host),
            escapeshellarg($port),
            escapeshellarg($db),
            escapeshellarg($user),
            escapeshellarg($pass),
            escapeshellarg(PHP_BINARY),
            $batch,
        );

        $procs = [];
        for ($i = 0; $i < $processes; $i++) {
            $procs[] = Process::fromShellCommandline($cmd, base_path());
        }

        foreach ($procs as $proc) {
            $proc->start();
        }

        foreach ($procs as $proc) {
            $proc->wait();
        }

        $debug = '';
        foreach ($procs as $i => $proc) {
            $debug .= sprintf("P%d:\n%s%s\n", $i + 1, $proc->getOutput(), $proc->getErrorOutput());
            $this->assertSame(0, $proc->getExitCode(), $debug);
        }

        $processing = Invoice::query()->where('status', Invoice::STATUS_PROCESSING)->count();
        $pending = Invoice::query()->where('status', Invoice::STATUS_PENDING)->count();
        $events = OutboxEvent::query()->count();
        $duplicateEvents = DB::table('outbox_events')
            ->select('aggregate_id', DB::raw('count(*) as c'))
            ->groupBy('aggregate_id')
            ->havingRaw('count(*) > 1')
            ->count();

        $this->assertSame($total, $processing, $debug);
        $this->assertSame(0, $pending, $debug);
        $this->assertSame($total, $events, $debug);
        $this->assertSame(0, $duplicateEvents, $debug);
        $this->assertSame($total, (int) DB::table('outbox_events')->distinct()->count('event_uuid'), $debug);
    }

    private function seedPendingInvoices(int $count, string $prefix): void
    {
        $now = now();
        $rows = [];
        for ($i = 1; $i <= $count; $i++) {
            $rows[] = [
                'invoice_number' => sprintf('%s-%06d', $prefix, $i),
                'status' => Invoice::STATUS_PENDING,
                'locked_at' => null,
                'lock_token' => null,
                'attempts' => 0,
                'processed_at' => null,
                'signed_at' => null,
                'created_at' => $now,
                'updated_at' => $now,
            ];
            if (count($rows) === 500) {
                DB::table('invoices')->insert($rows);
                $rows = [];
            }
        }
        if ($rows !== []) {
            DB::table('invoices')->insert($rows);
        }
    }
}
