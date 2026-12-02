<?php

declare(strict_types=1);

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::table('invoice_signature_requests', function (Blueprint $table): void {
            $table->string('lock_owner', 64)->nullable()->after('status');
            $table->char('lock_token', 36)->nullable()->after('lock_owner');
            $table->timestamp('lease_expires_at', 3)->nullable()->after('lock_token');
            $table->timestamp('locked_at', 3)->nullable()->after('lease_expires_at');
            $table->unsignedSmallInteger('attempts')->default(0)->after('locked_at');
            $table->timestamp('next_retry_at', 3)->nullable()->after('attempts');
            $table->string('last_error_code', 64)->nullable()->after('next_retry_at');
            $table->text('last_error')->nullable()->after('last_error_code');
            $table->timestamp('completed_at', 3)->nullable()->after('last_error');
            $table->string('provider_reference', 128)->nullable()->after('completed_at');
            $table->string('provider_request_state', 32)->default('not_sent')->after('provider_reference');
            $table->string('provider_idempotency_key', 128)->nullable()->after('provider_request_state');
            $table->timestamp('dispatched_at', 3)->nullable()->after('provider_idempotency_key');

            $table->index(['status', 'lease_expires_at'], 'isr_status_lease_idx');
            $table->index(['status', 'next_retry_at'], 'isr_status_retry_idx');
            $table->index(['provider_request_state', 'lease_expires_at'], 'isr_prs_lease_idx');
        });

        Schema::create('invoice_signature_attempts', function (Blueprint $table): void {
            $table->id();
            $table->foreignId('invoice_signature_request_id')
                ->constrained('invoice_signature_requests')
                ->cascadeOnDelete();
            $table->unsignedBigInteger('invoice_id');
            $table->unsignedSmallInteger('attempt_no');
            $table->string('lock_owner', 64)->nullable();
            $table->char('lock_token', 36)->nullable();
            $table->string('provider_idempotency_key', 128)->nullable();
            $table->string('provider_request_state_before', 32)->nullable();
            $table->string('provider_request_state_after', 32)->nullable();
            $table->string('result_state', 32);
            $table->string('error_code', 64)->nullable();
            $table->text('error_message')->nullable();
            $table->string('provider_reference', 128)->nullable();
            $table->json('provider_response_snapshot')->nullable();
            $table->timestamp('started_at', 3)->nullable();
            $table->timestamp('dispatched_at', 3)->nullable();
            $table->timestamp('finished_at', 3)->nullable();
            $table->timestamp('lease_expires_at', 3)->nullable();
            $table->timestamps(3);

            $table->unique(['invoice_signature_request_id', 'attempt_no'], 'isr_attempt_unique');
            $table->index(['invoice_id', 'created_at'], 'isr_attempt_invoice_created_idx');
        });

        // Backfill conservador. Orden importante:
        // 1) processing legado => reconciliation_required/unknown (nunca auto-reclamar).
        // 2) completed con evidencia fuerte de ?xito => confirmed.
        // 3) completed sin evidencia fuerte => unknown (conservador, sin tocar provider_response).
        // provider_response se preserva intacto en todos los casos.
        DB::table('invoice_signature_requests')
            ->where('status', 'processing')
            ->update([
                'status' => 'reconciliation_required',
                'provider_request_state' => 'unknown',
                'lock_owner' => null,
                'lock_token' => null,
                'lease_expires_at' => null,
                'locked_at' => null,
                'next_retry_at' => null,
                'last_error_code' => 'legacy_processing_backfill',
                'last_error' => 'Backfill conservador: processing legado sin evidencia de dispatch; requiere reconciliaci?n',
                'updated_at' => now(),
            ]);

        // Evidencia fuerte seg?n mark_completed(): provider_response.signature string no vac?a
        // y provider_response.status == "signed". JSON_TYPE/JSON_EXTRACT/JSON_UNQUOTE compatibles con MySQL 8.4.
        DB::statement(<<<'SQL'
            UPDATE invoice_signature_requests
            SET provider_request_state = 'confirmed',
                updated_at = CURRENT_TIMESTAMP(3)
            WHERE status = 'completed'
              AND provider_response IS NOT NULL
              AND JSON_TYPE(JSON_EXTRACT(provider_response, '$.signature')) = 'STRING'
              AND JSON_UNQUOTE(JSON_EXTRACT(provider_response, '$.signature')) <> ''
              AND JSON_UNQUOTE(JSON_EXTRACT(provider_response, '$.status')) = 'signed'
        SQL);

        // Cualquier completed sin evidencia fuerte queda unknown (conservador).
        DB::table('invoice_signature_requests')
            ->where('status', 'completed')
            ->whereRaw("(provider_request_state IS NULL OR provider_request_state <> 'confirmed')")
            ->update([
                'provider_request_state' => 'unknown',
                'last_error_code' => DB::raw("COALESCE(last_error_code, 'legacy_completed_unverified')"),
                'last_error' => DB::raw("COALESCE(last_error, 'Backfill conservador: completed legado sin evidencia fuerte de firma; requiere verificaci?n')"),
                'updated_at' => now(),
            ]);
    }

    public function down(): void
    {
        Schema::dropIfExists('invoice_signature_attempts');

        Schema::table('invoice_signature_requests', function (Blueprint $table): void {
            $table->dropIndex('isr_status_lease_idx');
            $table->dropIndex('isr_status_retry_idx');
            $table->dropIndex('isr_prs_lease_idx');
            $table->dropColumn([
                'lock_owner',
                'lock_token',
                'lease_expires_at',
                'locked_at',
                'attempts',
                'next_retry_at',
                'last_error_code',
                'last_error',
                'completed_at',
                'provider_reference',
                'provider_request_state',
                'provider_idempotency_key',
                'dispatched_at',
            ]);
        });
    }
};
