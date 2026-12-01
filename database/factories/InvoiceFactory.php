<?php

declare(strict_types=1);

namespace Database\Factories;

use App\Models\Invoice;
use Illuminate\Database\Eloquent\Factories\Factory;
use Illuminate\Support\Str;

/**
 * @extends Factory<Invoice>
 */
final class InvoiceFactory extends Factory
{
    protected $model = Invoice::class;

    /**
     * @return array<string, mixed>
     */
    public function definition(): array
    {
        return [
            'external_id' => (string) Str::uuid(),
            'source' => 'sandbox',
            'invoice_number' => 'INV-'.Str::upper(Str::substr((string) Str::uuid(), 0, 12)),
            'issued_at' => now(),
            'total_amount' => 125.50,
            'currency' => 'USD',
            'status' => Invoice::STATUS_PENDING,
            'attempts' => 0,
            'payload' => ['source' => 'sandbox'],
        ];
    }

    public function dispatched(): self
    {
        return $this->state(fn (): array => [
            'status' => Invoice::STATUS_DISPATCHED,
            'dispatched_at' => now(),
        ]);
    }

    public function failed(): self
    {
        return $this->state(fn (): array => [
            'status' => Invoice::STATUS_FAILED,
            'last_error' => 'Error de prueba',
        ]);
    }
}
