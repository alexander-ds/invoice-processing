<?php

declare(strict_types=1);

namespace App\Models;

use Database\Factories\OutboxEventFactory;
use Illuminate\Database\Eloquent\Factories\HasFactory;
use Illuminate\Database\Eloquent\Model;

class OutboxEvent extends Model
{
    public const STATUS_PENDING = 'pending';

    public const STATUS_PUBLISHED = 'published';

    public const STATUS_FAILED = 'failed';

    /** @use HasFactory<OutboxEventFactory> */
    use HasFactory;

    protected $fillable = [
        'event_uuid',
        'aggregate_type',
        'aggregate_id',
        'event_type',
        'payload',
        'available_at',
        'published_at',
        'attempts',
        'last_error',
    ];

    /**
     * @return array<string, string>
     */
    protected function casts(): array
    {
        return [
            'payload' => 'array',
            'available_at' => 'datetime',
            'published_at' => 'datetime',
            'attempts' => 'integer',
            'aggregate_id' => 'integer',
        ];
    }
}
