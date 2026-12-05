-- PerioVision 1.3.0 · Esquema equivalente para SQLite (uso local sin servidor y pruebas automatizadas)
-- Mismas tablas, columnas y restricciones que sql/postgresql/01_esquema.sql, con los tipos de SQLite.
-- Las claves foráneas se activan en cada conexión con PRAGMA foreign_keys = ON (ver db.py).

CREATE TABLE IF NOT EXISTS roles (
    rol         TEXT PRIMARY KEY,
    descripcion TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS usuarios (
    usuario           TEXT PRIMARY KEY CHECK (length(usuario) BETWEEN 3 AND 32),
    rol               TEXT NOT NULL REFERENCES roles (rol),
    pwd_algoritmo     TEXT NOT NULL DEFAULT 'pbkdf2_sha256' CHECK (pwd_algoritmo = 'pbkdf2_sha256'),
    pwd_iteraciones   INTEGER NOT NULL CHECK (pwd_iteraciones >= 100000),
    pwd_sal           TEXT NOT NULL,
    pwd_hash          TEXT NOT NULL,
    creado_utc        TEXT NOT NULL,
    ultimo_acceso_utc TEXT,
    intentos_fallidos INTEGER NOT NULL DEFAULT 0 CHECK (intentos_fallidos >= 0),
    bloqueado_hasta   TEXT,
    debe_cambiar      INTEGER NOT NULL DEFAULT 1,
    nombres           TEXT,
    apellidos         TEXT,
    correo            TEXT,
    cop               TEXT,
    especialidad      TEXT,
    fecha_nacimiento  TEXT
);

CREATE TABLE IF NOT EXISTS casos (
    codigo_caso      TEXT PRIMARY KEY CHECK (length(codigo_caso) BETWEEN 2 AND 40),
    usuario          TEXT REFERENCES usuarios (usuario) ON DELETE SET NULL,
    resultado        TEXT NOT NULL,
    fecha_analisis   TEXT NOT NULL,
    fecha_validacion TEXT NOT NULL,
    huella_imagen    TEXT,
    informe          TEXT NOT NULL,
    registro_tecnico TEXT NOT NULL,
    informe_pdf      BLOB NOT NULL,
    imagen_anotada   BLOB NOT NULL,
    registrado_utc   TEXT NOT NULL,
    actualizado_utc  TEXT
);
CREATE INDEX IF NOT EXISTS ix_casos_usuario ON casos (usuario);
CREATE INDEX IF NOT EXISTS ix_casos_registrado ON casos (registrado_utc DESC);

CREATE TABLE IF NOT EXISTS hallazgos (
    codigo_caso TEXT    NOT NULL REFERENCES casos (codigo_caso) ON DELETE CASCADE,
    n           INTEGER NOT NULL CHECK (n >= 1),
    clase       TEXT    NOT NULL,
    confianza   REAL    NOT NULL CHECK (confianza BETWEEN 0 AND 1),
    ubicacion   TEXT    NOT NULL,
    x1 REAL NOT NULL, y1 REAL NOT NULL, x2 REAL NOT NULL, y2 REAL NOT NULL,
    PRIMARY KEY (codigo_caso, n)
);
CREATE INDEX IF NOT EXISTS ix_hallazgos_clase ON hallazgos (clase);

CREATE TABLE IF NOT EXISTS auditoria (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    utc     TEXT NOT NULL,
    evento  TEXT NOT NULL,
    usuario TEXT,
    actor   TEXT,
    detalle TEXT
);
CREATE INDEX IF NOT EXISTS ix_auditoria_utc ON auditoria (utc DESC);
CREATE INDEX IF NOT EXISTS ix_auditoria_evento ON auditoria (evento);

CREATE TABLE IF NOT EXISTS configuracion (
    clave           TEXT PRIMARY KEY,
    valor           TEXT NOT NULL,
    actualizado_utc TEXT NOT NULL
);
