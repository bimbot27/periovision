-- PerioVision 1.3.0 · Esquema de la base de datos (PostgreSQL 14 o superior; probado en 16)
-- Se ejecuta al iniciar la aplicación y es idempotente: no borra ni modifica datos existentes.
-- Producción: Neon (PostgreSQL gestionado). La cadena de conexión va en los secrets de Streamlit,
-- nunca en el repositorio.

-- Catálogo de roles (solo dos: RF de control de acceso)
CREATE TABLE IF NOT EXISTS roles (
    rol         VARCHAR(20)  PRIMARY KEY,
    descripcion VARCHAR(120) NOT NULL
);

-- Usuarios: la contraseña se guarda solo como hash PBKDF2-HMAC-SHA256 con sal (RNF de seguridad)
CREATE TABLE IF NOT EXISTS usuarios (
    usuario           VARCHAR(32)  PRIMARY KEY CHECK (usuario ~ '^[a-z0-9._-]{3,32}$'),
    rol               VARCHAR(20)  NOT NULL REFERENCES roles (rol),
    pwd_algoritmo     VARCHAR(20)  NOT NULL DEFAULT 'pbkdf2_sha256' CHECK (pwd_algoritmo = 'pbkdf2_sha256'),
    pwd_iteraciones   INTEGER      NOT NULL CHECK (pwd_iteraciones >= 100000),
    pwd_sal           VARCHAR(64)  NOT NULL,
    pwd_hash          VARCHAR(128) NOT NULL,
    creado_utc        TIMESTAMPTZ  NOT NULL DEFAULT now(),
    ultimo_acceso_utc TIMESTAMPTZ,
    intentos_fallidos SMALLINT     NOT NULL DEFAULT 0 CHECK (intentos_fallidos >= 0),
    bloqueado_hasta   TIMESTAMPTZ,
    debe_cambiar      BOOLEAN      NOT NULL DEFAULT TRUE,
    nombres           VARCHAR(60),
    apellidos         VARCHAR(60),
    correo            VARCHAR(120),
    cop               VARCHAR(6),
    especialidad      VARCHAR(60),
    fecha_nacimiento  DATE
);

-- Casos validados: informe para personas, registro técnico, PDF e imagen anotada sin metadatos
CREATE TABLE IF NOT EXISTS casos (
    codigo_caso      VARCHAR(40) PRIMARY KEY CHECK (codigo_caso ~ '^[A-Za-z0-9_-]{2,40}$'),
    usuario          VARCHAR(32) REFERENCES usuarios (usuario) ON DELETE SET NULL,
    resultado        VARCHAR(30) NOT NULL,
    fecha_analisis   VARCHAR(20) NOT NULL,
    fecha_validacion VARCHAR(20) NOT NULL,
    huella_imagen    CHAR(64),
    informe          JSONB       NOT NULL,
    registro_tecnico JSONB       NOT NULL,
    informe_pdf      BYTEA       NOT NULL,
    imagen_anotada   BYTEA       NOT NULL,
    registrado_utc   TIMESTAMPTZ NOT NULL DEFAULT now(),
    actualizado_utc  TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_casos_usuario ON casos (usuario);
CREATE INDEX IF NOT EXISTS ix_casos_registrado ON casos (registrado_utc DESC);

-- Hallazgos confirmados por el profesional (uno por cuadro); se borran con su caso
CREATE TABLE IF NOT EXISTS hallazgos (
    codigo_caso VARCHAR(40)  NOT NULL REFERENCES casos (codigo_caso) ON DELETE CASCADE,
    n           SMALLINT     NOT NULL CHECK (n >= 1),
    clase       VARCHAR(20)  NOT NULL,
    confianza   NUMERIC(5,4) NOT NULL CHECK (confianza BETWEEN 0 AND 1),
    ubicacion   VARCHAR(40)  NOT NULL,
    x1 REAL NOT NULL, y1 REAL NOT NULL, x2 REAL NOT NULL, y2 REAL NOT NULL,
    PRIMARY KEY (codigo_caso, n)
);
CREATE INDEX IF NOT EXISTS ix_hallazgos_clase ON hallazgos (clase);

-- Auditoría: sin clave foránea a usuarios para conservar los intentos con usuarios inexistentes
-- y el rastro de cuentas eliminadas
CREATE TABLE IF NOT EXISTS auditoria (
    id      BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    utc     TIMESTAMPTZ  NOT NULL DEFAULT now(),
    evento  VARCHAR(40)  NOT NULL,
    usuario VARCHAR(40),
    actor   VARCHAR(40),
    detalle VARCHAR(300)
);
CREATE INDEX IF NOT EXISTS ix_auditoria_utc ON auditoria (utc DESC);
CREATE INDEX IF NOT EXISTS ix_auditoria_evento ON auditoria (evento);

-- Parámetros de la aplicación (umbral, tamaño de análisis, sesión, autorización del modelo)
CREATE TABLE IF NOT EXISTS configuracion (
    clave           VARCHAR(40) PRIMARY KEY,
    valor           TEXT        NOT NULL,
    actualizado_utc TIMESTAMPTZ NOT NULL DEFAULT now()
);
