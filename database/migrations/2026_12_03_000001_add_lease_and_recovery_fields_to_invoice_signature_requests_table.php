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

        // Backfill conservador: processing legado sin evidencia confiable => reconciliation_required/unknown.
        // No se auto-reclama. provider_response se preserva intacto.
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
                'last_error' => 'Backfill conservador: processing legado sin evidencia de dispatch; requiere reconciliación',
                'updated_at' => now(),
            ]);

        // Completed existentes: marcar confirmed solo si provider_response contiene evidencia de firma.
        DB::table('invoice_signature_requests')
            ->where('status', 'completed')
            ->whereNotNull('provider_response')
            ->update([
                'provider_request_state' => 'confirmed',
                'provider_idempotency_key' => DB::raw('provider_idempotency_key'),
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
