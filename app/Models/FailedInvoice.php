<?php

declare(strict_types=1);

namespace App\Models;

use Database\Factories\FailedInvoiceFactory;
use Illuminate\Database\Eloquent\Factories\HasFactory;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;

class FailedInvoice extends Model
{
    /** @use HasFactory<FailedInvoiceFactory> */
    use HasFactory;

    protected $fillable = [
        'invoice_id',
        'reason',
        'attempts',
        'next_retry_at',
        'status',
        'last_error',
    ];

    /**
     * @return array<string, string>
     */
    protected function casts(): array
    {
        return [
            'next_retry_at' => 'datetime',
            'attempts' => 'integer',
        ];
    }

    public function invoice(): BelongsTo
    {
        return $this->belongsTo(Invoice::class);
    }
}
