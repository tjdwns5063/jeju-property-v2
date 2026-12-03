"""Read-only sessions. The API shares a bounded pool across its request threads."""
from contextlib import asynccontextmanager, contextmanager
import os

import psycopg
from psycopg.rows import dict_row

pool = None


def settings():
    return {
        'host': os.getenv('PGHOST', '127.0.0.1'),
        'port': os.getenv('PGPORT', '5433'),
        'dbname': os.getenv('PGDATABASE', 'jeju_property_v2'),
        'user': os.getenv('PGUSER', 'jeju_v2'),
        'password': os.getenv('PGPASSWORD', ''),
        'connect_timeout': 5,
        'row_factory': dict_row,
        'options': '-c timezone=UTC -c default_transaction_read_only=on -c statement_timeout=15000',
    }


@asynccontextmanager
async def lifespan(app):
    from psycopg_pool import ConnectionPool

    global pool
    pool = ConnectionPool(kwargs=settings(), min_size=0, max_size=int(os.getenv('API_POOL_SIZE', '8')),
                          timeout=5, max_waiting=32, check=ConnectionPool.check_connection, open=False)
    pool.open()
    try:
        yield
    finally:
        pool.close()
        pool = None


@contextmanager
def connection():
    # Offline replay scripts also use this context manager outside FastAPI.
    with (pool.connection() if pool is not None else psycopg.connect(**settings())) as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        yield conn
