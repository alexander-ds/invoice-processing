<?php

declare(strict_types=1);

namespace App\Models;

use Database\Factories\FailedInvoiceFactory;
use Illuminate\Database\Eloquent\Builder;
use Illuminate\Database\Eloquent\Factories\HasFactory;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;

class FailedInvoice extends Model
{
    /** @use HasFactory<FailedInvoiceFactory> */
    use HasFactory;

    protected $fillable = [
        'invoice_id',
        'invoice_uuid',
        'error_class',
        'error_message',
        'attempts',
        'context',
        'failed_at',
        'resolved_at',
    ];

    /**
     * @return array<string, string>
     */
    protected function casts(): array
    {
        return [
            'context' => 'array',
            'attempts' => 'integer',
            'failed_at' => 'datetime',
            'resolved_at' => 'datetime',
        ];
    }

    public function invoice(): BelongsTo
    {
        return $this->belongsTo(Invoice::class);
    }

    /**
     * @param  Builder<FailedInvoice>  $query
     */
    public function scopeUnresolved(Builder $query): void
    {
        $query->whereNull('resolved_at');
    }
}
