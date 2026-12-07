from typing import Optional

import asyncio
import logging
import asyncpg
from dotenv import load_dotenv

from bulmaai.config import load_settings

_pool: Optional[asyncpg.Pool] = None
load_dotenv()
settings = load_settings()
log = logging.getLogger(__name__)

# Postgres refuses connections for a few seconds after a host reboot ("the database system is starting up").
_CONNECT_ATTEMPTS = 13
_CONNECT_RETRY_SECONDS = 5
_STARTING_UP = (asyncpg.CannotConnectNowError, asyncpg.ConnectionDoesNotExistError, ConnectionRefusedError)


def _build_dsn() -> str:
    """
    Build a PostgreSQL DSN string from environment variables.

    POSTGRES_DSN (full URL) overrides the individual pieces.
    Otherwise uses PGHOST, PGPORT, PGUSER, PGPASSWORD, PGDATABASE.
    """
    dsn = settings.POSTGRES_DSN
    if dsn:
        return dsn

    host = settings.PGHOST
    port = settings.PGPORT
    user = settings.PGUSER
    password = settings.PGPASSWORD
    database = settings.PGDB

    # postgresql://user:password@host:port/dbname
    if password:
        return f"postgresql://{user}:{password}@{host}:{port}/{database}"
    else:
        return f"postgresql://{user}@{host}:{port}/{database}"


async def init_db_pool(
    *,
    min_size: int = 1,
    max_size: int = 10,
    wait: bool = False,
) -> asyncpg.Pool:
    """
    Initialize the global asyncpg connection pool.

    wait=True (bot startup only) retries while Postgres is still starting up.
    """
    global _pool
    if _pool is not None:
        return _pool

    dsn = _build_dsn()
    attempts = _CONNECT_ATTEMPTS if wait else 1
    for attempt in range(1, attempts + 1):
        try:
            _pool = await asyncpg.create_pool(
                dsn=dsn,
                min_size=min_size,
                max_size=max_size,
                command_timeout=60,
            )
            return _pool
        except _STARTING_UP as exc:
            if attempt == attempts:
                raise
            log.info("Postgres not ready (%s), retry %d/%d", exc, attempt, attempts - 1)
            await asyncio.sleep(_CONNECT_RETRY_SECONDS)
    raise AssertionError("unreachable")


async def get_pool() -> asyncpg.Pool:
    """
    Get the global connection pool.

    If the pool is not initialized, it will be initialized automatically
    to ensure a connection is always available.
    """
    global _pool
    if _pool is None:
        log.info("Pool not initialized, initializing now...")
        _pool = await init_db_pool()
    return _pool


async def close_db_pool() -> None:
    """
    Close the connection pool gracefully (e.g. on shutdown).
    """
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None
