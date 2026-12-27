"""
Production Database Adapter for KI.AI.
Supports managed PostgreSQL (Render / Supabase via DATABASE_URL) with connection
pooling and automatic SQLite fallback for local development and unit testing.
"""

from contextlib import contextmanager
import logging
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)


def normalize_database_url(raw_url: Optional[str] = None) -> str:
    """Normalizes DATABASE_URL (postgres:// -> postgresql://) and enforces TLS for remote hosts."""
    url = (raw_url if raw_url is not None else os.environ.get("DATABASE_URL", "")).strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if is_postgres_url(url) and "sslmode=" not in url.lower():
        lower_u = url.lower()
        is_local = any(h in lower_u for h in ("@localhost", "@127.0.0.1", "localhost:", "127.0.0.1:"))
        if not is_local:
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}sslmode=require"
    return url


def is_postgres_url(url: str) -> bool:
    """Returns True when URL targets PostgreSQL."""
    return url.startswith("postgresql://") or url.startswith("postgresql+")


class DictRow(dict):
    """Dictionary row supporting both row['col'] and row[idx] indexing like sqlite3.Row."""

    def __init__(self, columns: List[str], values: Iterable[Any]):
        pairs = list(zip(columns, values))
        super().__init__(pairs)
        self._values = list(values)

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


class PostgresCursorWrapper:
    """Adapts SQLite-style '?' parameterized queries cleanly to PostgreSQL '%s'."""

    _INSERT_OR_IGNORE_RE = re.compile(
        r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\s+(.+)$", re.IGNORECASE | re.DOTALL
    )
    _DATETIME_OFFSET_RE = re.compile(
        r"datetime\(\s*'now'\s*,\s*'\+(\d+)\s+days'\s*\)", re.IGNORECASE
    )

    def __init__(self, pg_cursor):
        self._cur = pg_cursor
        self.lastrowid: Optional[int] = None

    @property
    def rowcount(self) -> int:
        return self._cur.rowcount

    def _translate_sql(self, sql: str) -> Tuple[str, bool]:
        """Translates SQLite idioms into PostgreSQL syntax cleanly."""
        s = sql.strip()
        s = self._DATETIME_OFFSET_RE.sub(
            lambda m: f"(CURRENT_TIMESTAMP + INTERVAL '{int(m.group(1))} days')", s
        )
        s = s.replace("datetime('now')", "CURRENT_TIMESTAMP")

        m_ignore = self._INSERT_OR_IGNORE_RE.match(s)
        if m_ignore:
            s = f"INSERT INTO {m_ignore.group(1).rstrip(';')} ON CONFLICT DO NOTHING;"

        out = []
        in_quote = False
        i = 0
        while i < len(s):
            ch = s[i]
            if ch == "'" and (i == 0 or s[i - 1] != "\\"):
                in_quote = not in_quote
                out.append(ch)
            elif ch == "?" and not in_quote:
                out.append("%s")
            else:
                out.append(ch)
            i += 1
        translated = "".join(out)

        wants_returning = False
        upper = translated.upper().lstrip()
        if (
            upper.startswith("INSERT INTO")
            and "RETURNING " not in upper
            and "ON CONFLICT DO NOTHING" not in upper
        ):
            wants_returning = True
        return translated, wants_returning

    _NO_SERIAL_ID_TABLES = frozenset({
        "user_profiles",
        "user_preferences",
        "customer_memory_preferences",
        "session_plans",
        "auth_sessions",
        "schema_migrations",
    })

    def execute(self, sql: str, params: Tuple[Any, ...] = ()) -> "PostgresCursorWrapper":
        translated, wants_returning = self._translate_sql(sql)
        if wants_returning:
            m_tbl = re.match(r"^\s*INSERT\s+INTO\s+([a-zA-Z0-9_]+)", translated, re.IGNORECASE)
            if m_tbl and m_tbl.group(1).lower() in self._NO_SERIAL_ID_TABLES:
                wants_returning = False

        if wants_returning:
            no_semi = translated.rstrip().rstrip(";")
            try:
                self._cur.execute("SAVEPOINT _ki_ret_sp;")
                if params:
                    self._cur.execute(f"{no_semi} RETURNING id;", params)
                else:
                    self._cur.execute(f"{no_semi} RETURNING id;")
                row = self._cur.fetchone()
                self._cur.execute("RELEASE SAVEPOINT _ki_ret_sp;")
                self.lastrowid = row[0] if row else None
                return self
            except Exception:
                self._cur.execute("ROLLBACK TO SAVEPOINT _ki_ret_sp;")
                self._cur.execute("RELEASE SAVEPOINT _ki_ret_sp;")
        if params:
            self._cur.execute(translated, params)
        else:
            self._cur.execute(translated)
        self.lastrowid = None
        return self

    def executemany(self, sql: str, seq_of_params: Iterable[Tuple[Any, ...]]) -> None:
        translated, _ = self._translate_sql(sql)
        self._cur.executemany(translated, seq_of_params)

    def fetchone(self) -> Optional[DictRow]:
        row = self._cur.fetchone()
        if row is None:
            return None
        cols = [d[0] for d in self._cur.description] if self._cur.description else []
        return DictRow(cols, row)

    def fetchall(self) -> List[DictRow]:
        rows = self._cur.fetchall()
        if not rows:
            return []
        cols = [d[0] for d in self._cur.description] if self._cur.description else []
        return [DictRow(cols, r) for r in rows]


class PostgresConnectionWrapper:
    """Thin wrapper matching sqlite3.Connection ergonomics."""

    def __init__(self, conn):
        self._conn = conn

    def cursor(self) -> PostgresCursorWrapper:
        return PostgresCursorWrapper(self._conn.cursor())

    def execute(self, sql: str, params: Tuple[Any, ...] = ()) -> PostgresCursorWrapper:
        cur = self.cursor()
        cur.execute(sql, params)
        return cur

    def executescript(self, script: str) -> None:
        with self._conn.cursor() as cur:
            cur.execute(script)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()


class DatabaseAdapter:
    """
    Unified connection manager supporting PostgreSQL connection pooling (production)
    and thread-safe SQLite connections (local development).
    """

    def __init__(
        self,
        db_path: Optional[Path] = None,
        database_url: Optional[str] = None,
        min_pool: int = 1,
        max_pool: int = 15,
    ):
        self.db_path = Path(db_path) if db_path else None
        self.database_url = normalize_database_url(database_url)
        is_prod = os.environ.get("FLASK_ENV", "").strip().lower() == "production"
        require_pg = os.environ.get("REQUIRE_POSTGRES", "").strip().lower() in {"true", "1", "yes"}
        if (is_prod or require_pg) and not is_postgres_url(self.database_url):
            raise RuntimeError(
                "Production configuration error: PostgreSQL DATABASE_URL is required (silent SQLite fallback is disabled)."
            )
        self.backend = "postgresql" if is_postgres_url(self.database_url) else "sqlite"
        self._pool = None
        self._pool_lock = threading.Lock()
        self._conn_last_ok: Dict[int, float] = {}
        self.min_pool = min_pool
        self.max_pool = max_pool

        if self.backend == "postgresql":
            self._init_pg_pool()
            health = self.health_check()
            if not health.get("healthy"):
                raise RuntimeError(f"PostgreSQL connection verification failed: {health.get('error', 'unknown error')}")

    def _init_pg_pool(self) -> None:
        with self._pool_lock:
            if self._pool is not None:
                return
            try:
                import psycopg2  # type: ignore
                import psycopg2.pool  # type: ignore
                last_err: Optional[Exception] = None
                for attempt in range(1, 4):
                    try:
                        self._pool = psycopg2.pool.ThreadedConnectionPool(
                            self.min_pool,
                            self.max_pool,
                            dsn=self.database_url,
                            connect_timeout=12,
                        )
                        logger.info("Initialized PostgreSQL ThreadedConnectionPool (max=%s).", self.max_pool)
                        return
                    except psycopg2.OperationalError as exc:
                        last_err = exc
                        logger.warning("Transient PostgreSQL pool init failure (attempt %s/3): %s", attempt, exc)
                        time.sleep(1.2 * attempt)
                raise last_err  # type: ignore[misc]
            except ImportError:
                try:
                    import psycopg_pool  # type: ignore
                    self._pool = psycopg_pool.ConnectionPool(
                        conninfo=self.database_url,
                        min_size=self.min_pool,
                        max_size=self.max_pool,
                    )
                    logger.info("Initialized psycopg3 ConnectionPool (max=%s).", self.max_pool)
                except ImportError as exc:
                    logger.error(
                        "DATABASE_URL targets PostgreSQL, but neither psycopg2 nor psycopg is installed: %s",
                        exc,
                    )
                    raise RuntimeError(
                        "PostgreSQL driver missing. Install psycopg2-binary or psycopg[binary]."
                    ) from exc

    @contextmanager
    def connection(self):
        """Yields a transactional connection with automatic commit/rollback."""
        if self.backend == "postgresql":
            if self._pool is None:
                self._init_pg_pool()
            if hasattr(self._pool, "getconn"):
                raw_conn = self._pool.getconn()
                # Verify pooled socket is alive (only ping if idle > 20s to avoid redundant remote RTTs)
                if getattr(raw_conn, "closed", 0):
                    self._conn_last_ok.pop(id(raw_conn), None)
                    self._pool.putconn(raw_conn, close=True)
                    raw_conn = self._pool.getconn()
                elif (time.monotonic() - self._conn_last_ok.get(id(raw_conn), 0.0)) > 20.0:
                    try:
                        with raw_conn.cursor() as ping_cur:
                            ping_cur.execute("SELECT 1;")
                        raw_conn.rollback()
                        self._conn_last_ok[id(raw_conn)] = time.monotonic()
                    except Exception:
                        self._conn_last_ok.pop(id(raw_conn), None)
                        try:
                            self._pool.putconn(raw_conn, close=True)
                        except Exception:
                            pass
                        raw_conn = self._pool.getconn()
                wrapper = PostgresConnectionWrapper(raw_conn)
                try:
                    yield wrapper
                    if not getattr(raw_conn, "closed", 0):
                        raw_conn.commit()
                        self._conn_last_ok[id(raw_conn)] = time.monotonic()
                except Exception:
                    if not getattr(raw_conn, "closed", 0):
                        try:
                            raw_conn.rollback()
                        except Exception:
                            pass
                    raise
                finally:
                    try:
                        is_closed = bool(getattr(raw_conn, "closed", 0))
                        if is_closed:
                            self._conn_last_ok.pop(id(raw_conn), None)
                        self._pool.putconn(raw_conn, close=is_closed)
                    except Exception:
                        pass
            else:
                with self._pool.connection() as raw_conn:
                    wrapper = PostgresConnectionWrapper(raw_conn)
                    try:
                        yield wrapper
                        raw_conn.commit()
                    except Exception:
                        raw_conn.rollback()
                        raise
            return

        assert self.db_path is not None, "SQLite db_path must be set when DATABASE_URL is absent"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=25.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def health_check(self) -> Dict[str, Any]:
        """Measures connection health and latency for monitoring & /healthz."""
        start = time.perf_counter()
        try:
            with self.connection() as conn:
                row = conn.execute("SELECT 1 AS ok;").fetchone()
                ok = bool(row and (row[0] == 1 or row.get("ok") == 1))
            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            return {
                "ok": ok,
                "healthy": ok,
                "backend": self.backend,
                "latency_ms": latency_ms,
                "target": "managed_postgres" if self.backend == "postgresql" else str(self.db_path),
            }
        except Exception as exc:
            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            return {
                "ok": False,
                "healthy": False,
                "backend": self.backend,
                "latency_ms": latency_ms,
                "error": str(exc),
            }

    def close(self) -> None:
        if self._pool is not None:
            try:
                if hasattr(self._pool, "closeall"):
                    self._pool.closeall()
                elif hasattr(self._pool, "close"):
                    self._pool.close()
            except Exception:
                pass
            self._pool = None
