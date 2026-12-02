<?php

declare(strict_types=1);

namespace App\Models;

use Database\Factories\InvoiceSignatureRequestFactory;
use Illuminate\Database\Eloquent\Factories\HasFactory;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;

class InvoiceSignatureRequest extends Model
{
    /** @use HasFactory<InvoiceSignatureRequestFactory> */
    use HasFactory;

    protected $fillable = [
        'invoice_id',
        'idempotency_key',
        'status',
        'provider_response',
    ];

    /**
     * @return array<string, string>
     */
    protected function casts(): array
    {
        return [
            'provider_response' => 'array',
        ];
    }

    public function invoice(): BelongsTo
    {
        return $this->belongsTo(Invoice::class);
    }
}
