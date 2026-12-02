<?php

declare(strict_types=1);

namespace Database\Factories;

use App\Models\Invoice;
use App\Models\InvoiceSignatureRequest;
use Illuminate\Database\Eloquent\Factories\Factory;

/**
 * @extends Factory<InvoiceSignatureRequest>
 */
final class InvoiceSignatureRequestFactory extends Factory
{
    protected $model = InvoiceSignatureRequest::class;

    /**
     * @return array<string, mixed>
     */
    public function definition(): array
    {
        return [
            'invoice_id' => Invoice::factory(),
            'idempotency_key' => (string) fake()->uuid(),
            'status' => 'pending',
            'provider_response' => null,
        ];
    }
}
