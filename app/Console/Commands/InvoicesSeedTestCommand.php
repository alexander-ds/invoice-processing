<?php

declare(strict_types=1);

namespace App\Console\Commands;

use Illuminate\Console\Command;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Str;

final class InvoicesSeedTestCommand extends Command
{
    protected $signature = 'invoices:seed-test
                            {--count=250000 : Cantidad de facturas pendientes a generar}
                            {--chunk=1000 : Tamaño de inserción por lote}';

    protected $description = 'Genera facturas pendientes de prueba en lotes, sin cargar modelos en memoria.';

    public function handle(): int
    {
        $count = (int) $this->option('count');
        $chunkSize = (int) $this->option('chunk');

        if ($count < 1 || $chunkSize < 1) {
            $this->error('Las opciones --count y --chunk deben ser mayores que 0.');

            return self::FAILURE;
        }

        $startedAt = hrtime(true);
        $now = now();
        $runId = Str::upper(Str::random(12));
        $inserted = 0;
        $remaining = $count;
        $sequence = 1;

        while ($remaining > 0) {
            $size = min($chunkSize, $remaining);
            $rows = [];

            for ($i = 0; $i < $size; $i++) {
                $rows[] = [
                    'invoice_number' => sprintf('INV-%s-%07d', $runId, $sequence++),
                    'status' => 'pending',
                    'locked_at' => null,
                    'lock_token' => null,
                    'attempts' => 0,
                    'processed_at' => null,
                    'signed_at' => null,
                    'created_at' => $now,
                    'updated_at' => $now,
                ];
            }

            // insertOrIgnore evita duplicar si se reintenta con la misma clave única generada,
            // aunque cada ejecución usa un runId nuevo para no chocar con datos existentes.
            $inserted += DB::table('invoices')->insertOrIgnore($rows);
            $remaining -= $size;
            unset($rows);
        }

        $elapsedMs = (hrtime(true) - $startedAt) / 1_000_000;

        $this->line(sprintf('Solicitadas: %d', $count));
        $this->line(sprintf('Insertadas realmente: %d', $inserted));
        $this->line(sprintf('Run ID: %s', $runId));
        $this->line(sprintf('Tiempo total (ms): %.2f', $elapsedMs));
        $this->line(sprintf('Memoria pico (bytes): %d', memory_get_peak_usage(true)));
        $this->info('Seed de facturas completado.');

        return self::SUCCESS;
    }
}
