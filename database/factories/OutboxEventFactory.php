<?php

declare(strict_types=1);

namespace Database\Factories;

use App\Models\OutboxEvent;
use Illuminate\Database\Eloquent\Factories\Factory;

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
            'event_uuid' => (string) fake()->uuid(),
            'aggregate_type' => 'invoice',
            'aggregate_id' => 1,
            'event_type' => 'invoice.signed',
            'payload' => ['invoice_id' => 1],
            'available_at' => now(),
            'published_at' => null,
            'attempts' => 0,
            'last_error' => null,
        ];
    }
}
