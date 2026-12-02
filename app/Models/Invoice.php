<?php

declare(strict_types=1);

namespace App\Models;

use Database\Factories\InvoiceFactory;
use Illuminate\Database\Eloquent\Factories\HasFactory;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\HasMany;
use Illuminate\Database\Eloquent\Relations\HasOne;

class Invoice extends Model
{
    public const STATUS_PENDING = 'pending';

    public const STATUS_PROCESSING = 'processing';

    public const STATUS_SIGNED = 'signed';

    public const STATUS_FAILED = 'failed';

    public const STATUSES = [
        self::STATUS_PENDING,
        self::STATUS_PROCESSING,
        self::STATUS_SIGNED,
        self::STATUS_FAILED,
    ];

    /** @use HasFactory<InvoiceFactory> */
    use HasFactory;

    protected $fillable = [
        'invoice_number',
        'status',
        'locked_at',
        'lock_token',
        'attempts',
        'processed_at',
        'signed_at',
    ];

    /**
     * @return array<string, string>
     */
    protected function casts(): array
    {
        return [
            'locked_at' => 'datetime',
            'processed_at' => 'datetime',
            'signed_at' => 'datetime',
            'attempts' => 'integer',
        ];
    }

    public function failedInvoice(): HasOne
    {
        return $this->hasOne(FailedInvoice::class);
    }

    public function signatureRequest(): HasOne
    {
        return $this->hasOne(InvoiceSignatureRequest::class);
    }

    public function outboxEvents(): HasMany
    {
        return $this->hasMany(OutboxEvent::class, 'aggregate_id')
            ->where('aggregate_type', 'invoice');
    }
}
