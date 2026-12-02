import asyncio, os
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
async def main():
    url=f"mysql+asyncmy://{os.environ.get('DB_USER','invoice_user')}:{os.environ.get('DB_PASSWORD','local_dev_db_password')}@{os.environ.get('DB_HOST','mysql')}:{os.environ.get('DB_PORT','3306')}/{os.environ.get('DB_NAME','invoice_processing_test')}"
    e=create_async_engine(url)
    async with e.begin() as c:
        r=await c.execute(text('SHOW COLUMNS FROM invoice_signature_requests'))
        print([row[0] for row in r])
        r=await c.execute(text("SHOW TABLES LIKE 'invoice_signature_attempts'"))
        print(r.fetchall())
    await e.dispose()
asyncio.run(main())
