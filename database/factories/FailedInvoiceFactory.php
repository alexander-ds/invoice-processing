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
            'reason' => 'Provider timeout',
            'attempts' => 1,
            'next_retry_at' => now()->addMinutes(5),
            'status' => 'pending',
            'last_error' => 'Timeout while waiting for signature provider',
        ];
    }
}
