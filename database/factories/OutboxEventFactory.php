<?php

declare(strict_types=1);

namespace Database\Factories;

use App\Models\Invoice;
use App\Models\OutboxEvent;
use Illuminate\Database\Eloquent\Factories\Factory;
use Illuminate\Support\Str;

/**
 * @extends Factory<OutboxEvent>
 */
final class OutboxEventFactory extends Factory
{
    protected $model = OutboxEvent::class;

    /**
     * @return array<string, mixed>
     */
    public function definition(): array
    {
        return [
            'event_id' => (string) Str::uuid(),
            'invoice_id' => Invoice::factory(),
            'event_type' => 'invoice.dispatched',
            'payload' => ['invoice_id' => 1],
            'status' => OutboxEvent::STATUS_PENDING,
            'available_at' => now(),
        ];
    }
}
