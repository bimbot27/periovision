"""Autenticación de PerioVision: usuarios, roles, hash de contraseñas y bloqueo por intentos.

- Contraseñas: PBKDF2-HMAC-SHA256 con sal aleatoria de 16 bytes y 600 000 iteraciones
  (recomendación OWASP 2023). Nunca se guarda ni se registra la contraseña en claro.
- Comparación en tiempo constante (hmac.compare_digest) y verificación ficticia para
  usuarios inexistentes, de modo que la respuesta no revela si el usuario existe.
- Bloqueo temporal tras 5 intentos fallidos consecutivos.
- Solo dos roles: "administrador" (mantenimiento) y "usuario" (uso de la web).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import string
import threading
from datetime import datetime, timedelta, timezone


from db import get_database, iso, utc_now

ROLES = ("administrador", "usuario")
ITERATIONS = 600_000
MAX_FAILED = 5
LOCK_MINUTES = 5
USERNAME_RE = re.compile(r"[a-z0-9._-]{3,32}")
SYMBOLS = "!@#$%^&*()-_=+[]{};:,.?/~"
GENERIC_ERROR = "Usuario o contraseña incorrectos."

_lock = threading.RLock()


class AuthError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def hash_password(password: str, salt: bytes | None = None, iterations: int = ITERATIONS) -> dict:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return {"algorithm": "pbkdf2_sha256", "iterations": iterations,
            "salt": base64.b64encode(salt).decode(), "hash": base64.b64encode(digest).decode()}


def verify_password(password: str, record: dict) -> bool:
    salt = base64.b64decode(record["salt"])
    expected = base64.b64decode(record["hash"])
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(record["iterations"]))
    return hmac.compare_digest(digest, expected)


_DUMMY = hash_password(secrets.token_urlsafe(16))


def validate_username(username: str) -> str:
    username = (username or "").strip().lower()
    if not USERNAME_RE.fullmatch(username):
        raise AuthError("El usuario debe tener de 3 a 32 caracteres: minúsculas, números, punto, guion o guion bajo.")
    return username


def password_problems(password: str, username: str = "") -> list[str]:
    problems = []
    if len(password or "") < 10:
        problems.append("al menos 10 caracteres")
    if not re.search(r"[a-z]", password or ""):
        problems.append("una minúscula")
    if not re.search(r"[A-Z]", password or ""):
        problems.append("una mayúscula")
    if not re.search(r"\d", password or ""):
        problems.append("un número")
    if not any(c in SYMBOLS for c in password or ""):
        problems.append("un símbolo")
    if username and username.lower() in (password or "").lower():
        problems.append("no contener el nombre de usuario")
    if len(password or "") > 128:
        problems.append("como máximo 128 caracteres")
    return problems


def validate_password(password: str, username: str = "") -> None:
    problems = password_problems(password, username)
    if problems:
        raise AuthError("La contraseña debe tener " + ", ".join(problems) + ".")


SPECIALTIES = ("Odontología general", "Periodoncia", "Radiología oral y maxilofacial", "Implantología", "Otra")
NAME_RE = re.compile(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ' -]{2,60}")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
COP_RE = re.compile(r"\d{1,6}")
PROFILE_FIELDS = ("nombres", "apellidos", "correo", "cop", "especialidad", "fecha_nacimiento")


def validate_profile(profile: dict, role: str) -> dict:
    """Normaliza y valida los datos generales. El COP es obligatorio para el rol usuario."""
    p = {k: str(profile.get(k) or "").strip() for k in PROFILE_FIELDS}
    errors = []
    for key, label in (("nombres", "Nombres"), ("apellidos", "Apellidos")):
        if not NAME_RE.fullmatch(p[key]):
            errors.append(f"{label}: de 2 a 60 letras")
        p[key] = " ".join(w[:1].upper() + w[1:] for w in p[key].split())
    p["correo"] = p["correo"].lower()
    if not EMAIL_RE.fullmatch(p["correo"]) or len(p["correo"]) > 120:
        errors.append("correo electrónico válido")
    if p["cop"] or role == "usuario":
        p["cop"] = p["cop"].lstrip("0") or p["cop"]
        if not COP_RE.fullmatch(p["cop"]):
            errors.append("N.º de COP de 1 a 6 dígitos")
    if p["especialidad"] and p["especialidad"] not in SPECIALTIES:
        errors.append("especialidad de la lista")
    if p["fecha_nacimiento"]:
        try:
            born = datetime.fromisoformat(p["fecha_nacimiento"]).date()
            age = (_now().date() - born).days / 365.25
            if not 18 <= age <= 100:
                errors.append("fecha de nacimiento (edad entre 18 y 100 años)")
            p["fecha_nacimiento"] = born.isoformat()
        except ValueError:
            errors.append("fecha de nacimiento AAAA-MM-DD")
    if errors:
        raise AuthError("Revisa: " + "; ".join(errors) + ".")
    return p


def profile_complete(profile: dict | None, role: str) -> bool:
    try:
        validate_profile(profile or {}, role)
        return True
    except AuthError:
        return False


def display_name(profile: dict | None, username: str) -> str:
    profile = profile or {}
    full = f"{profile.get('nombres', '')} {profile.get('apellidos', '')}".strip()
    return full or username


def generate_password(length: int = 16) -> str:
    alphabet = string.ascii_letters + string.digits + SYMBOLS
    while True:
        value = "".join(secrets.choice(alphabet) for _ in range(length))
        if not password_problems(value):
            return value


class UserStore:
    """Usuarios y auditoría en la base de datos (tablas usuarios y auditoria; ver sql/).

    `target`: URL de la base, objeto Database o ruta de la carpeta de datos (ver db.get_database).
    """

    def __init__(self, target):
        self.db = get_database(target)

    # ---------- conversión fila ↔ diccionario ----------
    @staticmethod
    def _profile(row: dict) -> dict:
        p = {k: str(row.get(k) or "") for k in PROFILE_FIELDS}
        p["fecha_nacimiento"] = iso(row.get("fecha_nacimiento")) or ""
        return p if any(p.values()) else {}

    @staticmethod
    def _password(row: dict) -> dict:
        return {"algorithm": row["pwd_algoritmo"], "iterations": row["pwd_iteraciones"],
                "salt": row["pwd_sal"], "hash": row["pwd_hash"]}

    def _get(self, conn, username: str, lock: bool = False) -> dict | None:
        sql = "SELECT * FROM usuarios WHERE usuario = :u @lock" if lock else "SELECT * FROM usuarios WHERE usuario = :u"
        found = self.db.rows(conn, sql, u=username)
        return found[0] if found else None

    def _require(self, conn, username: str) -> dict:
        row = self._get(conn, username, lock=True)
        if row is None:
            raise AuthError("Usuario no encontrado.")
        return row

    @staticmethod
    def _profile_params(profile: dict) -> dict:
        return {k: (profile.get(k) or None) for k in PROFILE_FIELDS}

    # ---------- auditoría ----------
    def audit(self, event: str, username: str = "", actor: str = "", detail: str = "") -> None:
        self.db.run("INSERT INTO auditoria (utc, evento, usuario, actor, detalle) "
                    "VALUES (@ts(:utc), :e, :u, :a, :d)",
                    utc=utc_now(), e=event[:40], u=(username or "")[:40], a=(actor or "")[:40],
                    d=(detail or "")[:300])

    def read_audit(self, limit: int = 200) -> list[dict]:
        rows = self.db.all("SELECT utc, evento, usuario, actor, detalle FROM auditoria ORDER BY id DESC LIMIT :n",
                           n=int(limit))
        return [{**r, "utc": iso(r["utc"])} for r in rows]

    def audit_jsonl(self) -> bytes:
        """Exportación completa de la auditoría en JSON Lines (de la más antigua a la más reciente)."""
        rows = self.db.all("SELECT utc, evento, usuario, actor, detalle FROM auditoria ORDER BY id")
        return "".join(json.dumps({**r, "utc": iso(r["utc"])}, ensure_ascii=False) + "\n"
                       for r in rows).encode("utf-8")

    # ---------- consultas ----------
    def count(self) -> int:
        return self.db.count("usuarios")

    def list_users(self) -> list[dict]:
        rows = self.db.all("SELECT * FROM usuarios ORDER BY usuario")
        return [{"usuario": r["usuario"], "rol": r["rol"], "creado": iso(r["creado_utc"]),
                 "ultimo_acceso": iso(r["ultimo_acceso_utc"]), "bloqueado": self._is_locked(r),
                 "intentos_fallidos": r["intentos_fallidos"], "debe_cambiar": bool(r["debe_cambiar"]),
                 "perfil": self._profile(r)} for r in rows]

    def get_profile(self, username: str) -> dict:
        row = self.db.one("SELECT * FROM usuarios WHERE usuario = :u", u=username)
        return self._profile(row) if row else {}

    def update_profile(self, username: str, profile: dict, actor: str, allow_cop: bool = False) -> dict:
        """Actualiza los datos generales. Solo el administrador (allow_cop) puede cambiar el COP."""
        with _lock, self.db.tx() as conn:
            row = self._require(conn, username)
            if not allow_cop and row.get("cop"):
                profile = {**profile, "cop": row["cop"]}
            clean = validate_profile(profile, row["rol"])
            conn.execute(self.db.sql("UPDATE usuarios SET nombres = :nombres, apellidos = :apellidos, correo = :correo, "
                              "cop = :cop, especialidad = :especialidad, "
                              "fecha_nacimiento = @date(:fecha_nacimiento) WHERE usuario = :u"),
                         {**self._profile_params(clean), "u": username})
        self.audit("perfil_actualizado", username, actor)
        return clean

    def exists(self, username: str) -> bool:
        return self.db.one("SELECT 1 AS x FROM usuarios WHERE usuario = :u", u=username) is not None

    @staticmethod
    def _is_locked(user: dict) -> bool:
        until = iso(user.get("bloqueado_hasta"))
        return bool(until) and datetime.fromisoformat(until) > _now()

    # ---------- altas y cambios ----------
    def create_user(self, username: str, password: str, role: str, actor: str = "sistema",
                    must_change: bool = True, profile: dict | None = None) -> None:
        username = validate_username(username)
        if role not in ROLES:
            raise AuthError("Rol no permitido. Use administrador o usuario.")
        validate_password(password, username)
        clean_profile = validate_profile(profile, role) if profile and any(profile.values()) else {}
        pwd = hash_password(password)
        with _lock, self.db.tx() as conn:
            if self._get(conn, username) is not None:
                raise AuthError("Ese usuario ya existe.")
            conn.execute(self.db.sql(
                "INSERT INTO usuarios (usuario, rol, pwd_algoritmo, pwd_iteraciones, pwd_sal, pwd_hash, creado_utc, "
                "intentos_fallidos, debe_cambiar, nombres, apellidos, correo, cop, especialidad, fecha_nacimiento) "
                "VALUES (:u, :rol, :alg, :it, :sal, :hash, @ts(:creado), 0, :dc, :nombres, :apellidos, "
                ":correo, :cop, :especialidad, @date(:fecha_nacimiento))"),
                {"u": username, "rol": role, "alg": pwd["algorithm"], "it": pwd["iterations"], "sal": pwd["salt"],
                 "hash": pwd["hash"], "creado": utc_now(), "dc": bool(must_change),
                 **self._profile_params(clean_profile)})
        self.audit("usuario_creado", username, actor, role)

    def authenticate(self, username: str, password: str) -> dict:
        """Devuelve {'usuario','rol','debe_cambiar','perfil'} o lanza AuthError con mensaje genérico."""
        try:
            username = validate_username(username)
        except AuthError:
            verify_password(password or "", _DUMMY)
            raise AuthError(GENERIC_ERROR) from None
        event, detail, error = "", "", ""
        with _lock, self.db.tx() as conn:
            user = self._get(conn, username, lock=True)
            if user is None:
                verify_password(password or "", _DUMMY)  # tiempo similar al de un usuario real
                event, detail, error = "acceso_fallido", "usuario inexistente", GENERIC_ERROR
            elif self._is_locked(user):
                event = "acceso_bloqueado"
                error = (f"Cuenta bloqueada temporalmente por intentos fallidos. Intente en {LOCK_MINUTES} "
                         "minutos o contacte al administrador.")
            elif not verify_password(password or "", self._password(user)):
                failed = user["intentos_fallidos"] + 1
                if failed >= MAX_FAILED:
                    until = (_now() + timedelta(minutes=LOCK_MINUTES)).isoformat()
                    conn.execute(self.db.sql("UPDATE usuarios SET intentos_fallidos = 0, "
                                      "bloqueado_hasta = @ts(:h) WHERE usuario = :u"),
                                 {"h": until, "u": username})
                    event, detail = "cuenta_bloqueada", f"{MAX_FAILED} intentos fallidos"
                else:
                    conn.execute(self.db.sql("UPDATE usuarios SET intentos_fallidos = :f WHERE usuario = :u"),
                                 {"f": failed, "u": username})
                    event, detail = "acceso_fallido", f"intento {failed}"
                error = GENERIC_ERROR
            else:
                conn.execute(self.db.sql("UPDATE usuarios SET intentos_fallidos = 0, bloqueado_hasta = NULL, "
                                  "ultimo_acceso_utc = @ts(:t) WHERE usuario = :u"),
                             {"t": utc_now(), "u": username})
        if error:
            self.audit(event, username, detail=detail)
            raise AuthError(error)
        self.audit("acceso_correcto", username, detail=user["rol"])
        return {"usuario": username, "rol": user["rol"], "debe_cambiar": bool(user["debe_cambiar"]),
                "perfil": self._profile(user)}

    def change_password(self, username: str, current: str, new: str) -> None:
        with _lock, self.db.tx() as conn:
            user = self._get(conn, username, lock=True)
            if user is None or not verify_password(current or "", self._password(user)):
                raise AuthError("La contraseña actual no es correcta.")
            if current == new:
                raise AuthError("La nueva contraseña debe ser distinta de la actual.")
            validate_password(new, username)
            self._set_password(conn, username, new, must_change=False)
        self.audit("contrasena_cambiada", username, username)

    def _set_password(self, conn, username: str, new: str, must_change: bool) -> None:
        pwd = hash_password(new)
        conn.execute(self.db.sql("UPDATE usuarios SET pwd_algoritmo = :alg, pwd_iteraciones = :it, pwd_sal = :sal, "
                          "pwd_hash = :hash, debe_cambiar = :dc, intentos_fallidos = 0, bloqueado_hasta = NULL "
                          "WHERE usuario = :u"),
                     {"alg": pwd["algorithm"], "it": pwd["iterations"], "sal": pwd["salt"], "hash": pwd["hash"],
                      "dc": must_change, "u": username})

    def reset_password(self, username: str, new: str, actor: str) -> None:
        validate_password(new, username)
        with _lock, self.db.tx() as conn:
            self._require(conn, username)
            self._set_password(conn, username, new, must_change=True)
        self.audit("contrasena_restablecida", username, actor)

    def unlock(self, username: str, actor: str) -> None:
        with _lock, self.db.tx() as conn:
            self._require(conn, username)
            conn.execute(self.db.sql("UPDATE usuarios SET intentos_fallidos = 0, bloqueado_hasta = NULL WHERE usuario = :u"),
                         {"u": username})
        self.audit("cuenta_desbloqueada", username, actor)

    def _admins(self, conn) -> int:
        return int(conn.execute(self.db.sql("SELECT COUNT(*) FROM usuarios WHERE rol = 'administrador'")).scalar())

    def set_role(self, username: str, role: str, actor: str) -> None:
        if role not in ROLES:
            raise AuthError("Rol no permitido.")
        with _lock, self.db.tx() as conn:
            user = self._require(conn, username)
            if user["rol"] == "administrador" and role != "administrador" and self._admins(conn) == 1:
                raise AuthError("Debe existir al menos un administrador.")
            conn.execute(self.db.sql("UPDATE usuarios SET rol = :r WHERE usuario = :u"), {"r": role, "u": username})
        self.audit("rol_cambiado", username, actor, role)

    def delete_user(self, username: str, actor: str) -> None:
        if username == actor:
            raise AuthError("No puede eliminar su propia cuenta.")
        with _lock, self.db.tx() as conn:
            user = self._require(conn, username)
            if user["rol"] == "administrador" and self._admins(conn) == 1:
                raise AuthError("Debe existir al menos un administrador.")
            conn.execute(self.db.sql("DELETE FROM usuarios WHERE usuario = :u"), {"u": username})
        self.audit("usuario_eliminado", username, actor)
