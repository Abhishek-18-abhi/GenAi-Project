"""PostgreSQL pg8000 wire parameter validation and pooled connection helpers."""

import math
import queue
import ssl
import time
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import pg8000.dbapi


class _PgResultCursor:
    """Thin dict-row wrapper over pg8000 DB-API cursor."""

    def __init__(self, cursor: Any) -> None:
        self._cursor = cursor

    @property
    def rowcount(self) -> int:
        return int(self._cursor.rowcount or 0)

    def _to_dict(self, row: tuple | None) -> dict | None:
        if row is None or not self._cursor.description:
            return None
        cols = [col[0] for col in self._cursor.description]
        return dict(zip(cols, row))

    def fetchone(self) -> dict | None:
        return self._to_dict(self._cursor.fetchone())

    def fetchall(self) -> list[dict]:
        rows = self._cursor.fetchall()
        if not rows or not self._cursor.description:
            return []
        cols = [col[0] for col in self._cursor.description]
        return [dict(zip(cols, row)) for row in rows]

    def executemany(self, sql: str, seq_of_params: list[tuple]) -> None:
        self._cursor.executemany(sql, seq_of_params)

    def __enter__(self) -> "_PgResultCursor":
        return self

    def __exit__(self, *args: object) -> None:
        self._cursor.close()


def sanitize_sql_params(params: tuple | list) -> tuple:
    """Validate and sanitize Python parameters passed to Postgres parameterized queries."""
    cleaned: list[Any] = []
    for val in params:
        if isinstance(val, float) and not math.isfinite(val):
            raise ValueError(f"Non-finite float parameter: {val!r}")
        if isinstance(val, str):
            cleaned.append(val.replace("\x00", ""))
        elif isinstance(val, (bytes, bytearray, memoryview)):
            cleaned.append(bytes(val))
        else:
            cleaned.append(val)
    return tuple(cleaned)


def validate_sql_params(sql: str, params: tuple | list) -> tuple[str, tuple]:
    """Validate SQL placeholders and parameter counts using pg8000's native format parser."""
    clean_params = sanitize_sql_params(params)
    try:
        statement, vals = pg8000.dbapi.convert_paramstyle("format", sql, clean_params)
    except Exception as exc:
        raise ValueError(f"Invalid SQL parameters for placeholders: {exc}") from exc
    if len(vals) != len(clean_params):
        raise ValueError(f"Expected {len(vals)} SQL parameters, got {len(clean_params)}")
    max_idx = 0
    i = 0
    in_sq = False
    while i < len(statement):
        ch = statement[i]
        if ch == "'":
            in_sq = not in_sq
        elif not in_sq and ch == "$" and i + 1 < len(statement) and statement[i + 1].isdigit():
            j = i + 1
            while j < len(statement) and statement[j].isdigit():
                j += 1
            max_idx = max(max_idx, int(statement[i + 1 : j]))
            i = j
            continue
        i += 1
    if max_idx != len(clean_params):
        raise ValueError(f"Expected {max_idx} SQL parameters, got {len(clean_params)}")
    return statement, tuple(vals)


def _open_raw_pg8000(dsn: str, autocommit: bool = False) -> Any:
    """Open a raw TLS-enabled pg8000 DB-API connection."""
    parsed = urlparse(dsn)
    query = parse_qs(parsed.query)
    sslmode = (query.get("sslmode") or ["require"])[0]
    ssl_ctx = None if sslmode == "disable" else ssl.create_default_context()
    raw = pg8000.dbapi.connect(
        user=unquote(parsed.username or ""),
        password=unquote(parsed.password or ""),
        host=parsed.hostname or "localhost",
        port=parsed.port or 5432,
        database=unquote((parsed.path or "/neondb").lstrip("/")),
        ssl_context=ssl_ctx,
        timeout=20,
    )
    # Pin PgBouncer transaction-pooled backends across pg8000 PARSE/DESCRIBE/BIND steps
    raw.autocommit = autocommit
    return raw


class _PgConnectionPool:
    """Bounded LIFO pool of warm TLS pg8000 connections to avoid per-query handshakes."""

    def __init__(
        self,
        dsn: str,
        autocommit: bool = True,
        max_size: int = 6,
        max_idle_seconds: float = 120.0,
    ) -> None:
        self._dsn = dsn
        self._autocommit = autocommit
        self._pool: queue.LifoQueue[tuple[Any, float]] = queue.LifoQueue(maxsize=max_size)
        self._max_idle_seconds = max_idle_seconds

    def acquire(self) -> tuple[Any, bool]:
        now = time.monotonic()
        while True:
            try:
                raw_conn, last_used = self._pool.get_nowait()
            except queue.Empty:
                return _open_raw_pg8000(self._dsn, autocommit=self._autocommit), False
            if now - last_used <= self._max_idle_seconds:
                return raw_conn, True
            try:
                raw_conn.close()
            except Exception:
                pass

    def release(self, raw_conn: Any, healthy: bool = True) -> None:
        if healthy:
            try:
                self._pool.put_nowait((raw_conn, time.monotonic()))
                return
            except queue.Full:
                pass
        try:
            raw_conn.close()
        except Exception:
            pass


class _PgConnectionWrapper:
    """Context-managed pg8000 connection using native wire parameters & transaction pinning."""

    def __init__(
        self,
        raw_conn: Any,
        manage_tx: bool = False,
        pool: _PgConnectionPool | None = None,
        from_pool: bool = False,
    ) -> None:
        self._conn = raw_conn
        self._manage_tx = manage_tx
        self._pool = pool
        self._from_pool = from_pool
        self._used = False

    def execute(self, sql: str, params: tuple | list | None = None) -> _PgResultCursor:
        clean_params = sanitize_sql_params(params) if params is not None else None
        try:
            cur = self._conn.cursor()
            if clean_params:
                cur.execute(sql, clean_params)
            else:
                cur.execute(sql)
            self._used = True
            return _PgResultCursor(cur)
        except (pg8000.exceptions.InterfaceError, OSError, EOFError):
            if not self._from_pool or self._used or self._pool is None:
                raise
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = _open_raw_pg8000(self._pool._dsn, autocommit=not self._manage_tx)
            self._from_pool = False
            cur = self._conn.cursor()
            if clean_params:
                cur.execute(sql, clean_params)
            else:
                cur.execute(sql)
            self._used = True
            return _PgResultCursor(cur)

    def cursor(self) -> _PgResultCursor:
        return _PgResultCursor(self._conn.cursor())

    def __enter__(self) -> "_PgConnectionWrapper":
        return self

    def __exit__(self, exc_type: object, *args: object) -> None:
        healthy = exc_type is None
        try:
            if self._manage_tx:
                if exc_type is None:
                    self._conn.commit()
                else:
                    self._conn.rollback()
        except Exception:
            healthy = False
        finally:
            if self._pool is not None:
                self._pool.release(self._conn, healthy=healthy)
            else:
                try:
                    self._conn.close()
                except Exception:
                    pass


def connect_pg8000(dsn: str, autocommit: bool = False) -> _PgConnectionWrapper:
    """Open a TLS-enabled pure-Python pg8000 connection from a Postgres URL."""
    raw = _open_raw_pg8000(dsn, autocommit=autocommit)
    return _PgConnectionWrapper(raw, manage_tx=not autocommit)


def _split_sql_statements(sql: str) -> list[str]:
    """Split a SQL script into statements while preserving $$...$$ blocks and strings."""
    statements: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(sql)
    in_single = False
    in_dollar = False

    while i < n:
        if not in_single and not in_dollar and sql.startswith("--", i):
            nl = sql.find("\n", i)
            if nl == -1:
                break
            i = nl + 1
            continue
        if not in_single and sql.startswith("$$", i):
            in_dollar = not in_dollar
            buf.append("$$")
            i += 2
            continue
        ch = sql[i]
        if ch == "'" and not in_dollar:
            if in_single and i + 1 < n and sql[i + 1] == "'":
                buf.append("''")
                i += 2
                continue
            in_single = not in_single
        if ch == ";" and not in_single and not in_dollar:
            stmt = "".join(buf).strip()
            if stmt:
                statements.append(stmt)
            buf = []
        else:
            buf.append(ch)
        i += 1

    tail = "".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements
