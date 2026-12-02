"""Async SQLite WAL database wrapper for Watch Hub."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

import aiosqlite

_active_tx_conn: ContextVar[aiosqlite.Connection | None] = ContextVar(
    "_active_tx_conn", default=None
)


class Database:
    """Async SQLite connection manager enforcing WAL mode, FK constraints, and busy timeout."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self._write_conn: aiosqlite.Connection | None = None
        self._read_conn: aiosqlite.Connection | None = None
        self._write_lock = asyncio.Lock()
        self._read_lock = asyncio.Lock()

    async def _configure_connection(
        self, conn: aiosqlite.Connection, *, read_only: bool = False
    ) -> None:
        conn.row_factory = aiosqlite.Row
        await conn.execute("PRAGMA foreign_keys=ON;")
        await conn.execute("PRAGMA busy_timeout=5000;")
        if read_only:
            await conn.execute("PRAGMA query_only=ON;")
        else:
            await conn.execute("PRAGMA journal_mode=WAL;")
            await conn.execute("PRAGMA synchronous=NORMAL;")

    async def connect(self) -> None:
        """Open write and read SQLite connections with strict PRAGMAs."""
        if self._write_conn is not None and self._read_conn is not None:
            return
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        write_conn = await aiosqlite.connect(
            self.db_path,
            timeout=30.0,
            isolation_level=None,
        )
        try:
            await self._configure_connection(write_conn, read_only=False)
            read_conn = await aiosqlite.connect(
                self.db_path,
                timeout=30.0,
                isolation_level=None,
            )
            try:
                await self._configure_connection(read_conn, read_only=True)
            except Exception:
                await read_conn.close()
                raise
        except Exception:
            await write_conn.close()
            raise

        self._write_conn = write_conn
        self._read_conn = read_conn

    async def close(self) -> None:
        """Close open SQLite connections cleanly."""
        if self._read_conn is not None:
            await self._read_conn.close()
            self._read_conn = None
        if self._write_conn is not None:
            await self._write_conn.close()
            self._write_conn = None

    def _require_connected(self) -> tuple[aiosqlite.Connection, aiosqlite.Connection]:
        if self._write_conn is None or self._read_conn is None:
            raise RuntimeError("Database is not connected; call connect() first")
        return self._write_conn, self._read_conn

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[aiosqlite.Connection]:
        """Run an atomic BEGIN IMMEDIATE transaction serialized on the write lock."""
        write_conn, _ = self._require_connected()
        existing = _active_tx_conn.get()
        if existing is not None:
            yield existing
            return

        async with self._write_lock:
            await write_conn.execute("BEGIN IMMEDIATE;")
            token = _active_tx_conn.set(write_conn)
            try:
                yield write_conn
            except Exception:
                await write_conn.execute("ROLLBACK;")
                raise
            else:
                await write_conn.execute("COMMIT;")
            finally:
                _active_tx_conn.reset(token)

    async def execute(self, sql: str, params: Iterable[Any] = ()) -> aiosqlite.Cursor:
        """Execute a mutating SQL statement safely."""
        tx_conn = _active_tx_conn.get()
        if tx_conn is not None:
            return await tx_conn.execute(sql, tuple(params))

        write_conn, _ = self._require_connected()
        async with self._write_lock:
            return await write_conn.execute(sql, tuple(params))

    async def executemany(
        self, sql: str, seq_of_params: Iterable[Iterable[Any]]
    ) -> aiosqlite.Cursor:
        """Execute a mutating statement across multiple parameter rows."""
        tx_conn = _active_tx_conn.get()
        if tx_conn is not None:
            return await tx_conn.executemany(sql, [tuple(p) for p in seq_of_params])

        write_conn, _ = self._require_connected()
        async with self._write_lock:
            return await write_conn.executemany(sql, [tuple(p) for p in seq_of_params])

    async def executescript(self, sql_script: str) -> None:
        """Execute a multi-statement DDL/migration script under the write lock."""
        write_conn, _ = self._require_connected()
        async with self._write_lock:
            await write_conn.executescript(sql_script)
            await write_conn.execute("PRAGMA foreign_keys=ON;")
            await write_conn.execute("PRAGMA busy_timeout=5000;")

    async def fetchone(
        self, sql: str, params: Iterable[Any] = ()
    ) -> aiosqlite.Row | None:
        """Fetch one row, reading from active transaction if present else WAL snapshot."""
        tx_conn = _active_tx_conn.get()
        if tx_conn is not None:
            async with tx_conn.execute(sql, tuple(params)) as cursor:
                return await cursor.fetchone()

        _, read_conn = self._require_connected()
        async with self._read_lock:
            async with read_conn.execute(sql, tuple(params)) as cursor:
                return await cursor.fetchone()

    async def fetchall(
        self, sql: str, params: Iterable[Any] = ()
    ) -> list[aiosqlite.Row]:
        """Fetch all matching rows, reading from active transaction if present else WAL snapshot."""
        tx_conn = _active_tx_conn.get()
        if tx_conn is not None:
            async with tx_conn.execute(sql, tuple(params)) as cursor:
                return list(await cursor.fetchall())

        _, read_conn = self._require_connected()
        async with self._read_lock:
            async with read_conn.execute(sql, tuple(params)) as cursor:
                return list(await cursor.fetchall())
