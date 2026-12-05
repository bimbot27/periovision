"""Acceso a la base de datos de PerioVision (PostgreSQL en producción, SQLite en local y pruebas).

- Producción (Streamlit Community Cloud): PostgreSQL gestionado en Neon. La cadena de conexión se
  lee de la variable PERIOVISION_DB_URL o de los secrets (`[periovision] database_url`).
- Local y pruebas: si no hay cadena, se usa un archivo SQLite `periovision.db` en la carpeta de datos.
- El esquema vive en sql/<motor>/01_esquema.sql y sql/02_datos_iniciales.sql; se aplica al conectar
  y es idempotente (CREATE ... IF NOT EXISTS, ON CONFLICT DO NOTHING).
- Todas las consultas usan parámetros enlazados (:nombre); nunca se arma SQL con texto del usuario.
"""
from __future__ import annotations

import json
import os
import re
import threading
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import TextClause, create_engine, event, text
from sqlalchemy.engine import Connection
from sqlalchemy.pool import NullPool

SQL_DIR = Path(__file__).resolve().parent / "sql"
TABLES = ("roles", "usuarios", "configuracion", "casos", "hallazgos", "auditoria")  # orden de inserción
_TOKEN = re.compile(r"@(ts|json|date)\(:(\w+)\)")
_CASTS = {"ts": "TIMESTAMPTZ", "json": "JSONB", "date": "DATE"}
_engines: dict[str, Database] = {}
_engines_lock = threading.Lock()


def normalize_url(url: str) -> str:
    """postgres:// y postgresql:// (formato de Neon) → driver psycopg 3."""
    url = url.strip()
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def resolve_url(data_dir: str | Path) -> str:
    """Orden: PERIOVISION_DB_URL → secrets de Streamlit → SQLite local en la carpeta de datos."""
    url = os.environ.get("PERIOVISION_DB_URL", "").strip()
    if not url:
        try:
            import streamlit as st
            url = str(dict(st.secrets.get("periovision", {})).get("database_url", "")).strip()
        except Exception:  # sin archivo de secrets o fuera de Streamlit
            url = ""
    if url:
        return normalize_url(url)
    Path(data_dir).mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{(Path(data_dir) / 'periovision.db').resolve().as_posix()}"


def split_sql(script: str) -> list[str]:
    """Separa un script en sentencias (los scripts del proyecto no usan ';' dentro de literales)."""
    lines = [ln for ln in script.splitlines() if not ln.strip().startswith("--")]
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def iso(value) -> str | None:
    """TIMESTAMPTZ de PostgreSQL (datetime) o texto de SQLite → ISO 8601 con zona."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat(timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    value = str(value)
    if len(value) == 10:  # fecha sin hora (DATE)
        return date.fromisoformat(value).isoformat()
    return datetime.fromisoformat(value).isoformat(timespec="seconds")


def from_json(value):
    return value if isinstance(value, (dict, list)) else json.loads(value)


class Database:
    """Motor SQLAlchemy con utilidades mínimas: consultas parametrizadas y transacciones."""

    def __init__(self, url: str):
        self.url = normalize_url(url)
        if self.url.startswith("postgresql"):  # Neon cierra conexiones ociosas: se verifican y reciclan
            kwargs = {"pool_pre_ping": True, "pool_size": 3, "max_overflow": 2, "pool_recycle": 300}
        else:  # SQLite: sin pool, el archivo no queda abierto entre operaciones
            kwargs = {"poolclass": NullPool}
        self.engine = create_engine(self.url, **kwargs)
        self.dialect = self.engine.dialect.name  # "postgresql" o "sqlite"
        if self.dialect == "sqlite":
            event.listen(self.engine, "connect", _sqlite_pragmas)
        self.apply_schema()

    # ---------- esquema ----------
    def schema_scripts(self) -> list[Path]:
        return [SQL_DIR / self.dialect / "01_esquema.sql", SQL_DIR / "02_datos_iniciales.sql"]

    def apply_schema(self) -> None:
        with self.engine.begin() as conn:
            for script in self.schema_scripts():
                for stmt in split_sql(script.read_text(encoding="utf-8")):
                    conn.exec_driver_sql(stmt)

    # ---------- plantillas SQL que dependen del motor ----------
    def sql(self, statement: str) -> TextClause:
        """Traduce los marcadores de una plantilla SQL literal al motor en uso.

        @ts(:x), @json(:x) y @date(:x) → CAST(:x AS TIMESTAMPTZ | JSONB | DATE) en PostgreSQL y :x en
        SQLite; @lock → FOR UPDATE en PostgreSQL (SQLite ya serializa las escrituras). Los valores
        siempre viajan como parámetros enlazados: la plantilla nunca contiene datos del usuario.
        """
        pg = self.dialect == "postgresql"
        statement = _TOKEN.sub(lambda m: f"CAST(:{m[2]} AS {_CASTS[m[1]]})" if pg else f":{m[2]}", statement)
        return text(statement.replace(" @lock", " FOR UPDATE" if pg else ""))

    # ---------- consultas ----------
    @contextmanager
    def tx(self):
        """Transacción: confirma al salir sin error y revierte si hay una excepción."""
        with self.engine.begin() as conn:
            yield conn

    def rows(self, conn: Connection, sql: str, **params) -> list[dict]:
        return [dict(r._mapping) for r in conn.execute(self.sql(sql), params)]

    def all(self, sql: str, **params) -> list[dict]:
        with self.engine.connect() as conn:
            return self.rows(conn, sql, **params)

    def one(self, sql: str, **params) -> dict | None:
        found = self.all(sql, **params)
        return found[0] if found else None

    def scalar(self, sql: str, **params):
        with self.engine.connect() as conn:
            return conn.execute(self.sql(sql), params).scalar()

    def run(self, sql: str, **params) -> int:
        with self.tx() as conn:
            return conn.execute(self.sql(sql), params).rowcount

    def count(self, table: str) -> int:
        if table not in TABLES:
            raise ValueError(table)
        return int(self.scalar(f"SELECT COUNT(*) FROM {table}"))  # noqa: S608 (nombre de tabla de la lista fija)

    def describe(self) -> str:
        """Motor y destino sin credenciales, para mostrar en la app y en los registros."""
        if self.dialect == "sqlite":
            return "SQLite local"
        u = self.engine.url
        return f"PostgreSQL {u.host or ''}/{u.database or ''}".strip()

    def dispose(self) -> None:
        self.engine.dispose()


def _sqlite_pragmas(dbapi_conn, _record) -> None:
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA foreign_keys = ON")
    cur.execute("PRAGMA busy_timeout = 5000")
    cur.close()


def get_database(target: str | Path | Database) -> Database:
    """Una instancia por URL y por proceso (el motor mantiene el pool de conexiones).

    `target` puede ser una URL, un objeto Database o una ruta de la carpeta de datos (compatibilidad
    con la versión 1.2: una ruta a datos/usuarios.json o datos/casos usa datos/periovision.db).
    """
    if isinstance(target, Database):
        return target
    if isinstance(target, Path) or (isinstance(target, str) and "://" not in target):
        path = Path(target)
        folder = path.parent if path.suffix or path.name == "casos" else path
        url = resolve_url(folder)
    else:
        url = normalize_url(str(target))
    with _engines_lock:
        if url not in _engines:
            _engines[url] = Database(url)
        return _engines[url]


# ---------- configuración (tabla configuracion: clave → valor JSON) ----------
def load_settings(db: Database, defaults: dict) -> dict:
    rows = db.all("SELECT clave, valor FROM configuracion")
    return {**defaults, **{r["clave"]: json.loads(r["valor"]) for r in rows}}


def save_settings(db: Database, cfg: dict) -> None:
    """Inserta o actualiza cada parámetro (ON CONFLICT funciona en PostgreSQL y SQLite ≥ 3.24)."""
    with db.tx() as conn:
        for key, value in cfg.items():
            conn.execute(db.sql("INSERT INTO configuracion (clave, valor, actualizado_utc) "
                              "VALUES (:k, :v, @ts(:t)) ON CONFLICT (clave) DO UPDATE SET "
                              "valor = excluded.valor, actualizado_utc = excluded.actualizado_utc"),
                         {"k": str(key)[:40], "v": json.dumps(value), "t": utc_now()})
