<?php

declare(strict_types=1);

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('failed_invoices', function (Blueprint $table): void {
            $table->id();
            $table->foreignId('invoice_id')->constrained()->cascadeOnDelete();
            $table->uuid('invoice_uuid');
            $table->string('error_class', 255);
            $table->text('error_message');
            $table->unsignedSmallInteger('attempts')->default(0);
            $table->json('context')->nullable();
            $table->timestamp('failed_at')->useCurrent();
            $table->timestamp('resolved_at')->nullable();
            $table->timestamps();

            $table->index('invoice_uuid');
            $table->index(['invoice_id', 'resolved_at']);
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('failed_invoices');
    }
};
