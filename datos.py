"""Herramientas de datos del administrador: lote desidentificado (HU01/RF02), concordancia entre
lectores (I09) y respaldo/restauración con verificación de huellas (RNF07)."""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import re
import time
import zipfile
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from PIL import Image
from sqlalchemy import text

import core
from db import TABLES, from_json, get_database, iso

ORDINAL = {label: i for i, label in enumerate(core.LABELS)}  # Normal < Stage 1 < Stage 2 < Stage 3


# ─────────────────────────────── lote desidentificado ───────────────────────────────
def deidentify_batch(files: list[tuple[str, bytes]], batch_code: str,
                     patient_map: dict[str, str] | None = None) -> tuple[bytes, list[dict], bytes]:
    """Re-codifica cada imagen sin metadatos (EXIF, texto PNG, ICC) y con nombre codificado.

    Devuelve (zip del lote, filas del manifiesto, CSV de correspondencia para el custodio).
    El texto impreso en los píxeles NO se puede quitar automáticamente: requiere revisión visual.
    """
    if not re.fullmatch(r"[A-Za-z0-9_-]{2,20}", batch_code):
        raise core.ProductError("Código de lote: 2 a 20 letras, números, guion o guion bajo.")
    if not files:
        raise core.ProductError("Agrega al menos una imagen.")
    out, manifest, mapping = io.BytesIO(), [], io.StringIO()
    mw = csv.writer(mapping); mw.writerow(["nombre_original", "image_id", "patient_code"])
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for n, (name, data) in enumerate(files, 1):
            if len(data) > core.MAX_BYTES:
                raise core.ProductError(f"Imagen {n}: supera 20 MB.")
            try:
                with Image.open(io.BytesIO(data)) as src:
                    if src.format not in ("PNG", "JPEG") or src.width * src.height > core.MAX_PIXELS:
                        raise core.ProductError(f"Imagen {n}: formato o tamaño no admitido.")
                    mode = "L" if src.mode in ("L", "I;16", "I") else "RGB"
                    pixels = src.convert(mode)
                    clean = Image.frombytes(mode, pixels.size, pixels.tobytes())  # solo píxeles, sin metadatos
            except core.ProductError:
                raise
            except (OSError, ValueError) as e:
                raise core.ProductError(f"Imagen {n}: no se pudo leer.") from e
            buf = io.BytesIO(); clean.save(buf, format="PNG")
            image_id = f"{batch_code}_{n:04d}"
            zf.writestr(f"{image_id}.png", buf.getvalue())
            patient = (patient_map or {}).get(name, "")
            manifest.append({"image_id": image_id, "patient_code": patient,
                             "sha256": hashlib.sha256(buf.getvalue()).hexdigest(), "subset": ""})
            mw.writerow([name, image_id, patient])
        man = io.StringIO()
        w = csv.DictWriter(man, fieldnames=["image_id", "patient_code", "sha256", "subset"])
        w.writeheader(); w.writerows(manifest)
        zf.writestr("manifiesto.csv", man.getvalue())
        zf.writestr("LEEME.txt", "Lote desidentificado por PerioVision. Metadatos eliminados; nombres codificados.\n"
                                 "Pendiente: revisión visual de texto impreso en las imágenes y asignación de subset.\n"
                                 "La correspondencia con nombres originales se entrega aparte solo al custodio.\n")
    return out.getvalue(), manifest, mapping.getvalue().encode("utf-8")


def has_metadata(data: bytes) -> bool:
    with Image.open(io.BytesIO(data)) as im:
        return bool(im.info.get("exif") or im.getexif() or {k for k in im.info if k not in ("dpi",)})


# ─────────────────────────────── concordancia ───────────────────────────────
def weighted_kappa(pairs: list[tuple[str, str]], weights: str = "quadratic") -> float | None:
    """Kappa de Cohen ponderado para categorías ordinales (I09). None si no es calculable."""
    k = len(core.LABELS)
    if not pairs:
        return None
    obs = [[0] * k for _ in range(k)]
    for a, b in pairs:
        if a not in ORDINAL or b not in ORDINAL:
            raise core.ProductError(f"Categoría no válida: {a!r} / {b!r}.")
        obs[ORDINAL[a]][ORDINAL[b]] += 1
    n = len(pairs)
    rows = [sum(r) for r in obs]; cols = [sum(obs[i][j] for i in range(k)) for j in range(k)]
    w = lambda i, j: ((i - j) ** 2 if weights == "quadratic" else abs(i - j)) / ((k - 1) ** 2 if weights == "quadratic" else (k - 1))
    observed = sum(w(i, j) * obs[i][j] for i in range(k) for j in range(k)) / n
    expected = sum(w(i, j) * rows[i] * cols[j] for i in range(k) for j in range(k)) / (n * n)
    return None if expected == 0 else 1 - observed / expected


def read_readers_csv(data: bytes) -> list[tuple[str, str]]:
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    if not {"lector_1", "lector_2"} <= set(reader.fieldnames or []):
        raise core.ProductError("El CSV necesita las columnas lector_1 y lector_2.")
    return [(r["lector_1"].strip(), r["lector_2"].strip()) for r in reader]


# ─────────────────────────────── respaldo y restauración ───────────────────────────────
# El respaldo exporta cada tabla de la base de datos a JSON dentro de un zip con huellas SHA-256.
# Sirve igual para PostgreSQL (producción) y SQLite (local), y permite pasar datos de uno a otro.
TS_COLS = {"creado_utc", "ultimo_acceso_utc", "bloqueado_hasta", "registrado_utc", "actualizado_utc", "utc"}
JSON_COLS = {"informe", "registro_tecnico"}
DATE_COLS = {"fecha_nacimiento"}
BIN_COLS = {"informe_pdf", "imagen_anotada"}
SKIP_COLS = {"auditoria": {"id"}}  # identidad generada por el motor


def _export_value(col: str, value):
    if value is None:
        return None
    if col in BIN_COLS:
        return {"$b64": base64.b64encode(bytes(value)).decode()}
    if col in TS_COLS or col in DATE_COLS:
        return iso(value)
    if col in JSON_COLS:
        return from_json(value)
    if isinstance(value, Decimal):
        return float(value)
    return value


def _import_value(col: str, value):
    if value is None:
        return None
    if col in BIN_COLS:
        return base64.b64decode(value["$b64"])
    if col in JSON_COLS:
        return json.dumps(value, ensure_ascii=False, allow_nan=False)
    if col == "debe_cambiar":
        return bool(value)
    return value


def export_tables(target) -> dict[str, list[dict]]:
    db = get_database(target)
    order = {"auditoria": "id", "hallazgos": "codigo_caso, n"}
    out = {}
    for table in TABLES:
        rows = db.all(f"SELECT * FROM {table} ORDER BY {order.get(table, '1')}")  # noqa: S608 (lista fija)
        skip = SKIP_COLS.get(table, set())
        out[table] = [{c: _export_value(c, v) for c, v in r.items() if c not in skip} for r in rows]
    return out


def create_backup(target) -> tuple[bytes, dict]:
    """Zip con una exportación JSON por tabla + manifiesto de huellas SHA-256 y filas por tabla."""
    db = get_database(target)
    tables = export_tables(db)
    blobs = {f"{t}.json": json.dumps(rows, ensure_ascii=False, indent=1).encode("utf-8") for t, rows in tables.items()}
    manifest = {"version": core.VERSION, "motor": db.dialect,
                "creado_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "filas": {t: len(rows) for t, rows in tables.items()},
                "archivos": {name: hashlib.sha256(blob).hexdigest() for name, blob in blobs.items()}}
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, blob in blobs.items():
            zf.writestr("datos/" + name, blob)
        zf.writestr("manifiesto_respaldo.json", json.dumps(manifest, indent=2, ensure_ascii=False))
    return out.getvalue(), manifest


def _insert_sql(table: str, cols: list[str]) -> str:
    """Plantilla INSERT con marcadores de tipo (db.sql los traduce al motor)."""
    def mark(c: str) -> str:
        if c in TS_COLS:
            return f"@ts(:{c})"
        if c in JSON_COLS:
            return f"@json(:{c})"
        if c in DATE_COLS:
            return f"@date(:{c})"
        return f":{c}"
    return f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(mark(c) for c in cols)})"  # noqa: S608


def restore_backup(data: bytes, target) -> dict:
    """Verifica cada huella antes de tocar nada; luego reemplaza todas las tablas en UNA transacción
    (si algo falla, la base queda como estaba). Devuelve el informe de la restauración."""
    start = time.perf_counter()
    db = get_database(target)
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        manifest = json.loads(zf.read("manifiesto_respaldo.json"))
    except (zipfile.BadZipFile, KeyError, json.JSONDecodeError) as e:
        raise core.ProductError("El archivo no es un respaldo válido de PerioVision.") from e
    expected = {f"{t}.json" for t in TABLES}
    if set(manifest.get("archivos", {})) != expected:
        raise core.ProductError("El respaldo no corresponde a la versión con base de datos (faltan tablas).")
    tables = {}
    for name, digest in manifest["archivos"].items():
        try:
            blob = zf.read("datos/" + name)
        except KeyError as e:
            raise core.ProductError(f"Falta {name} en el respaldo.") from e
        if hashlib.sha256(blob).hexdigest() != digest:
            raise core.ProductError(f"Huella distinta en {name}: respaldo dañado o alterado.")
        tables[name[:-5]] = json.loads(blob)
    with db.tx() as conn:
        for table in reversed(TABLES):
            conn.execute(text(f"DELETE FROM {table}"))  # noqa: S608 (lista fija)
        for table in TABLES:
            rows = tables[table]
            if rows:
                cols = list(rows[0])
                conn.execute(db.sql(_insert_sql(table, cols)),
                             [{c: _import_value(c, r.get(c)) for c in cols} for r in rows])
    counts = {t: db.count(t) for t in TABLES}
    return {"archivos": len(tables), "filas": counts, "verificado": counts == manifest["filas"],
            "creado_utc": manifest["creado_utc"], "segundos": round(time.perf_counter() - start, 3)}


def backup_path(folder: Path, suffix: str = "") -> Path:
    """Nombre único y ordenable por fecha (dos respaldos en el mismo segundo no se pisan)."""
    import uuid
    return Path(folder) / f"respaldo_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}{suffix}.zip"


def auto_backup(data_dir: str | Path, keep: int = 7, max_age_h: float = 24, target=None) -> Path | None:
    """Respaldo diario automático (RNF07): crea uno si el último tiene más de 24 h; conserva 7."""
    folder = Path(data_dir) / "respaldos_datos"
    folder.mkdir(parents=True, exist_ok=True)
    existing = sorted(folder.glob("respaldo_*.zip"))
    if existing and time.time() - existing[-1].stat().st_mtime < max_age_h * 3600:
        return None
    data, _ = create_backup(target if target is not None else Path(data_dir))
    path = backup_path(folder)
    path.write_bytes(data)
    for old in sorted(folder.glob("respaldo_*.zip"))[:-keep]:
        old.unlink()
    return path


# ─────────────────────────────── protección de datos (I11) ───────────────────────────────
PATH_HINT = re.compile(r"[A-Za-z]:\\|[A-Za-z]:/|/Users/|/home/|\\Users\\\\")
HASH_ALGORITHMS = ("pbkdf2_sha256",)
SECRET_FIELD = re.compile(r'"(password|contrasena|clave)"\s*:|contrase(ñ|n)a\s*[:=]', re.I)


def audit_data_protection(target) -> dict:
    """Revisa los registros de la base (I11 = registros conformes / registros revisados × 100).

    Unidades revisadas: la tabla de usuarios, la tabla de auditoría y, por cada caso, su informe,
    su registro técnico y su imagen anotada. Reglas: contraseñas solo como hash PBKDF2; auditoría
    sin contraseñas; informes y registros sin rutas locales; imágenes sin metadatos.
    """
    db = get_database(target)
    reviewed, issues = 0, []
    users = db.all("SELECT usuario, pwd_algoritmo, pwd_hash FROM usuarios")
    if users:
        reviewed += 1
        for u in users:
            if u["pwd_algoritmo"] not in HASH_ALGORITHMS or len(u["pwd_hash"] or "") < 40:
                issues.append(f"usuarios: {u['usuario']} sin hash válido")
    audit = db.all("SELECT evento, detalle FROM auditoria")
    if audit:
        reviewed += 1
        if any(SECRET_FIELD.search(f"{a['evento']} {a['detalle'] or ''}") for a in audit):
            issues.append("auditoria: contiene un campo de contraseña")
    for c in db.all("SELECT codigo_caso, informe, registro_tecnico, imagen_anotada FROM casos ORDER BY codigo_caso"):
        code = c["codigo_caso"]
        for part in ("informe", "registro_tecnico"):
            reviewed += 1
            raw = json.dumps(from_json(c[part]), ensure_ascii=False)
            if PATH_HINT.search(raw):
                issues.append(f"casos/{code}/{part}: contiene una ruta local")
        reviewed += 1
        if has_metadata(bytes(c["imagen_anotada"])):
            issues.append(f"casos/{code}/imagen: imagen con metadatos")
    bad = len({i.split(":")[0] for i in issues})
    return {"revisados": reviewed, "conformes": reviewed - bad, "problemas": issues,
            "indicador_I11": round((reviewed - bad) / reviewed * 100, 1) if reviewed else None}
