"""Gold-layer access. Both backends expose the same `gold.*` star schema and accept `?` params.

Queries in analytics.py are written in the SQL subset shared by T-SQL and DuckDB:
no TOP/LIMIT, no dialect date functions (use DimDate columns), no bracketed identifiers.
"""

from __future__ import annotations

import logging
import os
import struct
import threading
import time
from pathlib import Path
from typing import Any, Protocol, Sequence

from settings import Settings

log = logging.getLogger(__name__)

Row = dict[str, Any]


class Database(Protocol):
    name: str

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[Row]: ...

    def ping(self) -> None: ...


class GoldNotBuiltError(RuntimeError):
    pass


# --------------------------------------------------------------------------- local DuckDB


class LocalDatabase:
    name = "local"

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()
        self._con = None

    def _connection(self):
        import duckdb

        with self._lock:
            if self._con is None:
                if not self.path.exists():
                    raise GoldNotBuiltError(
                        "The local gold database does not exist yet. Run the 'local_refresh' job "
                        "(POST /api/jobs/local_refresh/run) or `python -m ingest.cli`."
                    )
                self._con = duckdb.connect(str(self.path), read_only=True)
            return self._con

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[Row]:
        cur = self._connection().cursor()  # cursors are safe to use from worker threads
        try:
            cur.execute(sql, list(params))
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]
        finally:
            cur.close()

    def ping(self) -> None:
        self.query("SELECT count(*) AS n FROM gold.DimDate")

    def swap_in(self, built: Path) -> None:
        """Replace the gold file with a freshly built one (called by the local job runner)."""
        with self._lock:
            if self._con is not None:
                self._con.close()
                self._con = None
            os.replace(built, self.path)


# --------------------------------------------------------------------------- Fabric Warehouse

SQL_COPT_SS_ACCESS_TOKEN = 1256
SQL_SCOPE = "https://database.windows.net/.default"


class FabricDatabase:
    """Fabric Warehouse via its SQL endpoint (TDS, port 1433). Entra ID auth only."""

    name = "fabric"

    def __init__(self, s: Settings):
        if not s.fabric_sql_server:
            raise RuntimeError("FABRIC_SQL_SERVER is required when DATA_BACKEND=fabric")
        self.s = s
        self._credential = None
        self._token: tuple[bytes, float] | None = None
        self._lock = threading.Lock()

    def _conn_str(self) -> str:
        return (
            f"Server={self.s.fabric_sql_server},1433;Database={self.s.fabric_warehouse};"
            "Encrypt=yes;Connection Timeout=60;"
        )

    def _access_token(self) -> bytes:
        """Entra ID token packed for SQL_COPT_SS_ACCESS_TOKEN; refreshed 5 minutes before expiry."""
        with self._lock:
            if self._token and self._token[1] - time.time() > 300:
                return self._token[0]
            if self._credential is None:
                from azure.identity import ClientSecretCredential, DefaultAzureCredential

                if self.s.azure_client_id and self.s.azure_client_secret and self.s.azure_tenant_id:
                    self._credential = ClientSecretCredential(
                        self.s.azure_tenant_id, self.s.azure_client_id, self.s.azure_client_secret
                    )
                else:
                    self._credential = DefaultAzureCredential()
            tok = self._credential.get_token(SQL_SCOPE)
            raw = tok.token.encode("utf-16-le")
            packed = struct.pack(f"<I{len(raw)}s", len(raw), raw)
            self._token = (packed, float(tok.expires_on))
            return packed

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[Row]:
        import mssql_python

        # A token-keyed pool is not expiry-aware, so open a connection per query; the
        # driver pools the physical connection and the result cache in analytics.py
        # keeps the query count low.
        conn = mssql_python.connect(
            self._conn_str(), attrs_before={SQL_COPT_SS_ACCESS_TOKEN: self._access_token()}
        )
        try:
            cur = conn.cursor()
            if params:
                cur.execute(sql, list(params))
            else:
                cur.execute(sql)
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]
        finally:
            conn.close()

    def ping(self) -> None:
        self.query("SELECT count(*) AS n FROM gold.DimDate")


_db: Database | None = None
_db_lock = threading.Lock()


def get_database(s: Settings) -> Database:
    global _db
    with _db_lock:
        if _db is None:
            _db = FabricDatabase(s) if s.data_backend == "fabric" else LocalDatabase(s.duckdb_path)
        return _db
