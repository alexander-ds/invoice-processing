<?php

declare(strict_types=1);

return [
    'dispatch' => [
        'batch_size' => (int) env('INVOICE_DISPATCH_BATCH_SIZE', 500),
        'transaction_attempts' => (int) env('INVOICE_DISPATCH_TRANSACTION_ATTEMPTS', 3),
        // No se aplica globalmente: se pasa al job con `php -d memory_limit=32M`.
        'memory_limit_mb' => (int) env('INVOICE_PROCESS_MEMORY_LIMIT_MB', 32),
        // Reintentos cuando SKIP LOCKED devuelve vacío pero aún hay pendientes.
        'empty_claim_max_attempts' => (int) env('INVOICE_DISPATCH_EMPTY_CLAIM_MAX_ATTEMPTS', 10),
        'empty_claim_backoff_ms' => (int) env('INVOICE_DISPATCH_EMPTY_CLAIM_BACKOFF_MS', 50),
        'empty_claim_backoff_max_ms' => (int) env('INVOICE_DISPATCH_EMPTY_CLAIM_BACKOFF_MAX_MS', 1000),
    ],

    'outbox' => [
        'aggregate_type' => 'invoice',
        'event_type' => env('INVOICE_OUTBOX_EVENT_TYPE', 'invoice.dispatched'),
    ],

    'recovery' => [
        'max_attempts' => (int) env('INVOICE_RECOVERY_MAX_ATTEMPTS', 5),
        'batch_size' => (int) env('INVOICE_RECOVERY_BATCH_SIZE', 200),
        'lock_timeout_seconds' => (int) env('INVOICE_RECOVERY_LOCK_TIMEOUT_SECONDS', 300),
    ],
];
