import asyncio, os
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
async def main():
    url=f"mysql+asyncmy://{os.environ.get('DB_USER','invoice_user')}:{os.environ.get('DB_PASSWORD','local_dev_db_password')}@{os.environ.get('DB_HOST','mysql')}:{os.environ.get('DB_PORT','3306')}/{os.environ.get('DB_NAME','invoice_processing_test')}"
    e=create_async_engine(url)
    async with e.begin() as c:
        await c.execute(text("DELETE a FROM invoice_signature_attempts a JOIN invoice_signature_requests r ON a.invoice_signature_request_id=r.id JOIN invoices i ON r.invoice_id=i.id WHERE i.invoice_number IN ('INV-SIGN-RECON-001','INV-SIGN-CRASH-POST-001','INV-SIGN-CRASH-PRE-001')"))
        await c.execute(text("DELETE r FROM invoice_signature_requests r JOIN invoices i ON r.invoice_id=i.id WHERE i.invoice_number IN ('INV-SIGN-RECON-001','INV-SIGN-CRASH-POST-001','INV-SIGN-CRASH-PRE-001')"))
        await c.execute(text("DELETE FROM invoices WHERE invoice_number IN ('INV-SIGN-RECON-001','INV-SIGN-CRASH-POST-001','INV-SIGN-CRASH-PRE-001')"))
    await e.dispose()
asyncio.run(main())
print('ok')
