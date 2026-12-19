import os
from contextlib import contextmanager
from threading import Lock

import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool

load_dotenv()
DATABASE_URL = os.getenv("DATABASE_URL")

_pool = None
_pool_lock = Lock()


def get_pool():
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                if not DATABASE_URL:
                    raise RuntimeError("DATABASE_URL is not set in .env")
                # psycopg2 closes returned connections once the idle pool reaches minconn.
                # Keep minconn == maxconn so all five connections are reused and the pool is thread-safe.
                _pool = ThreadedConnectionPool(5, 5, DATABASE_URL)
    return _pool


@contextmanager
def cursor():
    pool = get_pool()
    conn = pool.getconn()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            yield cur
    finally:
        pool.putconn(conn)


def query(sql, params=None):
    with cursor() as cur:
        cur.execute(sql, params or {})
        return cur.fetchall()


@contextmanager
def transaction():
    """Cursor for writes: commits when the block ends, rolls back if anything raises."""
    pool = get_pool()
    conn = pool.getconn()
    try:
        conn.rollback()
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        pool.putconn(conn)
