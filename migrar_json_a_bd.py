"""Migra los datos de la versión 1.2 (archivos JSON) a la base de datos de la versión 1.3.

Lee datos/usuarios.json, datos/auditoria.jsonl, datos/config.json y datos/casos/<código>/ y los
inserta en la base configurada (PERIOVISION_DB_URL o, si no existe, SQLite en datos/periovision.db).
No borra los archivos originales. Si un usuario o un caso ya existe en la base, se omite.

Uso:  .venv\\Scripts\\python.exe migrar_json_a_bd.py [carpeta_de_datos]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from db import get_database, save_settings, utc_now
from informe import confirmed_items, location

ROOT = Path(__file__).resolve().parent


def migrate(data_dir: Path) -> dict:
    db = get_database(data_dir)
    done = {"usuarios": 0, "auditoria": 0, "casos": 0, "configuracion": 0, "omitidos": 0}
    users_file = data_dir / "usuarios.json"
    users = json.loads(users_file.read_text(encoding="utf-8")) if users_file.exists() else {}
    with db.tx() as conn:
        for name, u in users.items():
            if conn.execute(db.sql("SELECT 1 FROM usuarios WHERE usuario = :u"), {"u": name}).first():
                done["omitidos"] += 1
                continue
            p, pr = u["password"], u.get("profile") or {}
            conn.execute(db.sql(
                "INSERT INTO usuarios (usuario, rol, pwd_algoritmo, pwd_iteraciones, pwd_sal, pwd_hash, creado_utc, "
                "ultimo_acceso_utc, intentos_fallidos, bloqueado_hasta, debe_cambiar, nombres, apellidos, correo, cop, "
                "especialidad, fecha_nacimiento) VALUES (:u, :rol, :alg, :it, :sal, :hash, @ts(:c), @ts(:ua), "
                ":f, @ts(:b), :dc, :n, :a, :co, :cop, :e, @date(:fn))"),
                {"u": name, "rol": u["role"], "alg": p["algorithm"], "it": p["iterations"], "sal": p["salt"],
                 "hash": p["hash"], "c": u["created"], "ua": u.get("last_login"), "f": u.get("failed", 0),
                 "b": u.get("locked_until"), "dc": bool(u.get("must_change")), "n": pr.get("nombres") or None,
                 "a": pr.get("apellidos") or None, "co": pr.get("correo") or None, "cop": pr.get("cop") or None,
                 "e": pr.get("especialidad") or None, "fn": pr.get("fecha_nacimiento") or None})
            done["usuarios"] += 1
        audit_file = data_dir / "auditoria.jsonl"
        migrated = conn.execute(db.sql("SELECT 1 FROM auditoria WHERE evento = 'migracion_v12'")).first()
        lines = audit_file.read_text(encoding="utf-8").splitlines() if audit_file.exists() and not migrated else []
        for line in lines:
            if line.strip():
                r = json.loads(line)
                conn.execute(db.sql("INSERT INTO auditoria (utc, evento, usuario, actor, detalle) "
                                  "VALUES (@ts(:t), :e, :u, :a, :d)"),
                             {"t": r["utc"], "e": r["evento"], "u": r.get("usuario"), "a": r.get("actor"),
                              "d": r.get("detalle")})
                done["auditoria"] += 1
        if lines:  # marca: una segunda ejecución no duplica la auditoría
            conn.execute(db.sql("INSERT INTO auditoria (utc, evento, actor, detalle) VALUES (@ts(:t), "
                              "'migracion_v12', 'migrar_json_a_bd', :d)"), {"t": utc_now(), "d": f"{len(lines)} eventos"})
    config = data_dir / "config.json"
    if config.exists():
        cfg = json.loads(config.read_text(encoding="utf-8"))
        save_settings(db, cfg)
        done["configuracion"] = len(cfg)
    for folder in sorted((data_dir / "casos").glob("*/")) if (data_dir / "casos").exists() else []:
        report_file = folder / "informe.json"
        if not report_file.exists():
            continue
        report = json.loads(report_file.read_text(encoding="utf-8"))
        code = report["codigo_caso"]
        if db.one("SELECT 1 AS x FROM casos WHERE codigo_caso = :c", c=code):
            done["omitidos"] += 1
            continue
        user = report["profesional"]["usuario"]
        exists = db.one("SELECT 1 AS x FROM usuarios WHERE usuario = :u", u=user)
        db.run("INSERT INTO casos (codigo_caso, usuario, resultado, fecha_analisis, fecha_validacion, huella_imagen, "
               "informe, registro_tecnico, informe_pdf, imagen_anotada, registrado_utc) VALUES (:c, :u, :r, :fa, :fv, "
               ":h, @json(:inf), @json(:reg), :pdf, :img, @ts(:t))",
               c=code, u=user if exists else None, r=report["resultado_validacion"], fa=report["fecha_analisis"],
               fv=report["fecha_validacion"], h=report["imagen"]["huella_sha256"],
               inf=report_file.read_text(encoding="utf-8"),
               reg=(folder / "registro_tecnico.json").read_text(encoding="utf-8"),
               pdf=(folder / "informe.pdf").read_bytes(), img=(folder / "anotada.png").read_bytes(),
               t=json.loads((folder / "registro_tecnico.json").read_text(encoding="utf-8"))["created_utc"])
        snap = json.loads((folder / "registro_tecnico.json").read_text(encoding="utf-8"))
        for n, i in enumerate(confirmed_items(snap), 1):
            db.run("INSERT INTO hallazgos (codigo_caso, n, clase, confianza, ubicacion, x1, y1, x2, y2) "
                   "VALUES (:c, :n, :k, :p, :ub, :x1, :y1, :x2, :y2)", c=code, n=n, k=i["class"],
                   p=round(float(i["confidence"]), 4), ub=location(i["box"], tuple(snap["size"])),
                   x1=i["box"][0], y1=i["box"][1], x2=i["box"][2], y2=i["box"][3])
        done["casos"] += 1
    return done


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "datos"
    print(f"Base de destino: {get_database(target).describe()}")
    print(migrate(target))
