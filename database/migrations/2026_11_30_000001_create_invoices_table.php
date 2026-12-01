<?php

declare(strict_types=1);

use App\Models\Invoice;
use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('invoices', function (Blueprint $table): void {
            $table->id();
            $table->uuid('external_id')->unique();
            $table->string('source', 64);
            $table->string('invoice_number', 64);
            $table->dateTime('issued_at');
            $table->decimal('total_amount', 18, 2);
            $table->char('currency', 3)->default('USD');
            $table->string('status', 24)->default(Invoice::STATUS_PENDING);
            $table->unsignedSmallInteger('attempts')->default(0);
            $table->json('payload');
            $table->timestamp('dispatched_at')->nullable();
            $table->text('last_error')->nullable();
            $table->timestamps();

            $table->index(['status', 'id']);
            $table->index('created_at');
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('invoices');
    }
};
