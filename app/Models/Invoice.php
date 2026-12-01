<?php

declare(strict_types=1);

namespace App\Models;

use Database\Factories\InvoiceFactory;
use Illuminate\Database\Eloquent\Builder;
use Illuminate\Database\Eloquent\Factories\HasFactory;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\HasMany;

class Invoice extends Model
{
    public const STATUS_PENDING = 'pending';

    public const STATUS_DISPATCHED = 'dispatched';

    public const STATUS_FAILED = 'failed';

    public const STATUSES = [
        self::STATUS_PENDING,
        self::STATUS_DISPATCHED,
        self::STATUS_FAILED,
    ];

    /** @use HasFactory<InvoiceFactory> */
    use HasFactory;

    protected $fillable = [
        'external_id',
        'source',
        'invoice_number',
        'issued_at',
        'total_amount',
        'currency',
        'status',
        'attempts',
        'payload',
        'dispatched_at',
        'last_error',
    ];

    /**
     * @return array<string, string>
     */
    protected function casts(): array
    {
        return [
            'issued_at' => 'datetime',
            'dispatched_at' => 'datetime',
            'total_amount' => 'decimal:2',
            'payload' => 'array',
            'attempts' => 'integer',
        ];
    }

    public function outboxEvents(): HasMany
    {
        return $this->hasMany(OutboxEvent::class);
    }

    public function failures(): HasMany
    {
        return $this->hasMany(FailedInvoice::class);
    }

    /**
     * @param  Builder<Invoice>  $query
     */
    public function scopePending(Builder $query): void
    {
        $query->where('status', self::STATUS_PENDING);
    }

    /**
     * @param  Builder<Invoice>  $query
     */
    public function scopeDispatched(Builder $query): void
    {
        $query->where('status', self::STATUS_DISPATCHED);
    }

    /**
     * @param  Builder<Invoice>  $query
     */
    public function scopeFailed(Builder $query): void
    {
        $query->where('status', self::STATUS_FAILED);
    }
}
