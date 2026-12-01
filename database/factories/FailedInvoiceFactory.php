<?php

declare(strict_types=1);

namespace Database\Factories;

use App\Models\FailedInvoice;
use App\Models\Invoice;
use Illuminate\Database\Eloquent\Factories\Factory;

/**
 * @extends Factory<FailedInvoice>
 */
final class FailedInvoiceFactory extends Factory
{
    protected $model = FailedInvoice::class;

    /**
     * @return array<string, mixed>
     */
    public function definition(): array
    {
        return [
            'invoice_id' => Invoice::factory(),
            'invoice_uuid' => (string) fake()->uuid(),
            'error_class' => 'RuntimeException',
            'error_message' => 'Fallo de prueba',
            'attempts' => 1,
            'context' => ['stage' => 'dispatch'],
            'failed_at' => now(),
        ];
    }
}
