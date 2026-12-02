<?php

declare(strict_types=1);

namespace Database\Factories;

use App\Models\Invoice;
use Illuminate\Database\Eloquent\Factories\Factory;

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
            'invoice_number' => 'INV-'.fake()->unique()->numerify('##########'),
            'status' => Invoice::STATUS_PENDING,
            'locked_at' => null,
            'lock_token' => null,
            'attempts' => 0,
            'processed_at' => null,
            'signed_at' => null,
        ];
    }

    public function processing(): self
    {
        return $this->state(fn (): array => [
            'status' => Invoice::STATUS_PROCESSING,
            'locked_at' => now(),
            'lock_token' => fake()->uuid(),
        ]);
    }

    public function signed(): self
    {
        return $this->state(fn (): array => [
            'status' => Invoice::STATUS_SIGNED,
            'processed_at' => now(),
            'signed_at' => now(),
        ]);
    }

    public function failed(): self
    {
        return $this->state(fn (): array => [
            'status' => Invoice::STATUS_FAILED,
            'attempts' => 1,
        ]);
    }
}
