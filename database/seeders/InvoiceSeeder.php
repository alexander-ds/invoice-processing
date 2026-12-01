<?php

declare(strict_types=1);

namespace Database\Seeders;

use App\Models\Invoice;
use Illuminate\Database\Console\Seeds\WithoutModelEvents;
use Illuminate\Database\Seeder;

final class InvoiceSeeder extends Seeder
{
    use WithoutModelEvents;

    public function run(): void
    {
        // Dato de ejemplo para desarrollo local. Los tests usan RefreshDatabase y no lo consumen.
        Invoice::firstOrCreate(
            ['external_id' => '00000000-0000-4000-8000-000000000001'],
            [
                'source' => 'seed',
                'invoice_number' => 'INV-SEED-000001',
                'issued_at' => now(),
                'total_amount' => 100.00,
                'currency' => 'USD',
                'status' => Invoice::STATUS_PENDING,
                'attempts' => 0,
                'payload' => ['source' => 'seed', 'note' => 'Ejemplo local, no usar en pruebas'],
            ],
        );
    }
}
