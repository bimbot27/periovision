"""Pruebas 126-134: base de datos transaccional (versión 1.3.0) y prueba de estrés.

Se ejecutan sobre SQLite (archivo temporal). Si existe la variable PERIOVISION_TEST_PG_URL
(por ejemplo, el servicio PostgreSQL de GitHub Actions), las pruebas 133 y 134 repiten el
recorrido completo y la prueba de estrés contra PostgreSQL en una base creada para la ocasión.
"""
import json
import os
import statistics
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

import datos
from auth import AuthError, UserStore
from core import Case, DemoDetector, draw_detections, make_demo
from db import SQL_DIR, TABLES, Database, load_settings, normalize_url, save_settings, split_sql
from informe import CaseArchive, build_report
from pruebas.apoyo import PASSWORD, PERFIL, ROOT, percentile

PG_URL = os.environ.get("PERIOVISION_TEST_PG_URL", "").strip()
RESULTS: dict = {}


def fresh_pg_database() -> str:
    """Crea una base vacía en el servidor de prueba y devuelve su URL."""
    name = "pv_prueba_" + uuid.uuid4().hex[:8]
    admin = create_engine(normalize_url(PG_URL), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE DATABASE {name}"))
    admin.dispose()
    return normalize_url(PG_URL).rsplit("/", 1)[0] + "/" + name


def full_round_trip(test: unittest.TestCase, db: Database, demo: Path) -> None:
    """Registra, consulta, actualiza, elimina y restaura: el ciclo completo de los datos."""
    store, archive = UserStore(db), CaseArchive(db)
    store.create_user("dra.prueba", PASSWORD, "usuario", must_change=False, profile=PERFIL)
    store.create_user("admin.prueba", PASSWORD, "administrador", must_change=False)
    test.assertEqual(store.authenticate("dra.prueba", PASSWORD)["perfil"]["cop"], "54321")
    store.update_profile("dra.prueba", {**PERFIL, "especialidad": "Implantología"}, "dra.prueba")
    test.assertEqual(store.get_profile("dra.prueba")["especialidad"], "Implantología")
    case = Case(demo, "RT01"); case.quality(True); case.infer(DemoDetector()); case.review("aceptar", "dra_prueba")
    archive.save(case, build_report(case, "dra.prueba", store.get_profile("dra.prueba")),
                 draw_detections(case.image, case.data["runs"][-1]["original"]))
    test.assertEqual(len(archive.findings("RT01")), 1)
    case.review("descartar", "dra_prueba")  # revalidación: actualiza el mismo caso
    archive.save(case, build_report(case, "dra.prueba", store.get_profile("dra.prueba")), case.image)
    test.assertEqual(db.count("casos"), 1)
    test.assertEqual(archive.list()[0]["resultado_validacion"], "Rechazada")
    test.assertEqual(archive.findings("RT01"), [])
    save_settings(db, {"conf": 0.4}); save_settings(db, {"conf": 0.45})
    test.assertEqual(load_settings(db, {})["conf"], 0.45)
    backup, manifest = datos.create_backup(db)
    store.delete_user("dra.prueba", "admin.prueba")
    test.assertIsNone(db.one("SELECT usuario FROM casos WHERE codigo_caso = 'RT01'")["usuario"])
    report = datos.restore_backup(backup, db)
    test.assertTrue(report["verificado"])
    test.assertEqual(db.one("SELECT usuario FROM casos WHERE codigo_caso = 'RT01'")["usuario"], "dra.prueba")
    test.assertEqual(store.authenticate("dra.prueba", PASSWORD)["rol"], "usuario")


def stress(db: Database, threads: int = 8, ops: int = 25) -> dict:
    """Varios hilos registran eventos y consultan el historial a la vez; mide latencias y errores."""
    store, archive = UserStore(db), CaseArchive(db)
    times, errors, lock = [], [], threading.Lock()

    def worker(n: int) -> None:
        for i in range(ops):
            t = time.perf_counter()
            try:
                store.audit("estres", f"hilo{n}", detail=f"op {i}")
                archive.list()
                store.read_audit(20)
            except Exception as e:  # se cuentan, no se ocultan
                with lock:
                    errors.append(repr(e))
            with lock:
                times.append((time.perf_counter() - t) * 1000)

    before = db.scalar("SELECT COUNT(*) FROM auditoria WHERE evento = 'estres'")
    start = time.perf_counter()
    pool = [threading.Thread(target=worker, args=(n,)) for n in range(threads)]
    for th in pool:
        th.start()
    for th in pool:
        th.join()
    total = time.perf_counter() - start
    written = db.scalar("SELECT COUNT(*) FROM auditoria WHERE evento = 'estres'") - before
    return {"motor": db.dialect, "hilos": threads, "operaciones": threads * ops, "errores": len(errors),
            "eventos_escritos": int(written), "segundos": round(total, 2),
            "operaciones_por_segundo": round(threads * ops / total, 1),
            "p50_ms": round(statistics.median(times), 1), "p95_ms": round(percentile(times, 95), 1),
            "max_ms": round(max(times), 1), "detalle_errores": errors[:3]}


class BaseDatosTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        self.db = Database(f"sqlite:///{(self.root / 'pv.db').as_posix()}")
        self.demo = self.root / "demo.png"; make_demo(self.demo)

    def tearDown(self):
        self.db.dispose(); self.tmp.cleanup()

    def test_126_esquema_completo_e_idempotente(self):
        self.db.apply_schema(); self.db.apply_schema()  # aplicarlo otra vez no falla ni duplica
        names = {r["name"] for r in self.db.all("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertTrue(set(TABLES) <= names)
        self.assertEqual(self.db.count("roles"), 2)
        pg = (SQL_DIR / "postgresql" / "01_esquema.sql").read_text(encoding="utf-8")
        lite = (SQL_DIR / "sqlite" / "01_esquema.sql").read_text(encoding="utf-8")
        for table in TABLES:  # los dos scripts definen las mismas tablas
            self.assertIn(f"CREATE TABLE IF NOT EXISTS {table}", pg)
            self.assertIn(f"CREATE TABLE IF NOT EXISTS {table}", lite)
        for word in ("REFERENCES usuarios (usuario) ON DELETE SET NULL", "ON DELETE CASCADE", "JSONB", "BYTEA",
                     "TIMESTAMPTZ", "GENERATED ALWAYS AS IDENTITY"):
            self.assertIn(word, pg)

    def test_127_integridad_referencial(self):
        store, archive = UserStore(self.db), CaseArchive(self.db)
        case = Case(self.demo, "FK01"); case.quality(True); case.infer(DemoDetector()); case.review("aceptar", "nadie")
        with self.assertRaises(IntegrityError):  # un caso no puede apuntar a un usuario inexistente
            archive.save(case, build_report(case, "nadie", PERFIL), case.image)
        self.assertEqual(self.db.count("casos"), 0)
        self.assertEqual(self.db.count("hallazgos"), 0)  # la transacción no dejó hallazgos huérfanos
        store.create_user("ana.fk", PASSWORD, "usuario", must_change=False, profile=PERFIL)
        store.create_user("admin.fk", PASSWORD, "administrador", must_change=False)
        archive.save(case, build_report(case, "ana.fk", PERFIL), case.image)
        archive.delete("FK01")
        self.assertEqual(self.db.count("hallazgos"), 0)  # ON DELETE CASCADE
        with self.assertRaises(IntegrityError):
            self.db.run("INSERT INTO usuarios (usuario, rol, pwd_iteraciones, pwd_sal, pwd_hash, creado_utc) "
                        "VALUES ('x.rol', 'superusuario', 600000, 's', 'h', '2026-01-01T00:00:00+00:00')")

    def test_128_transaccion_se_revierte_completa(self):
        store = UserStore(self.db)
        store.create_user("ana.tx", PASSWORD, "usuario", must_change=False)
        with self.assertRaises(RuntimeError):
            with self.db.tx() as conn:
                conn.execute(text("UPDATE usuarios SET rol = 'administrador' WHERE usuario = 'ana.tx'"))
                conn.execute(text("DELETE FROM auditoria"))
                raise RuntimeError("fallo a mitad de la operación")
        self.assertEqual(store.list_users()[0]["rol"], "usuario")
        self.assertGreater(self.db.count("auditoria"), 0)
        backup, _ = datos.create_backup(self.db)
        broken = backup.replace(b"usuario", b"usuarix", 1)  # zip dañado: no se toca la base
        with self.assertRaises(Exception):
            datos.restore_backup(broken, self.db)
        self.assertEqual(store.authenticate("ana.tx", PASSWORD)["usuario"], "ana.tx")

    def test_129_registrar_consultar_actualizar_y_persistir(self):
        full_round_trip(self, self.db, self.demo)
        url = self.db.url; self.db.dispose()
        reopened = Database(url)  # nueva conexión, como tras un reinicio de la app
        self.assertEqual(reopened.count("casos"), 1)
        self.assertEqual(UserStore(reopened).authenticate("dra.prueba", PASSWORD)["usuario"], "dra.prueba")
        reopened.dispose()

    def test_130_consultas_de_seguimiento_se_ejecutan(self):
        full_round_trip(self, self.db, self.demo)
        queries = split_sql((SQL_DIR / "03_consultas.sql").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(queries), 7)
        for q in queries:
            self.assertTrue(q.lstrip().upper().startswith("SELECT"), q[:40])
            self.db.all(q)
        by_result = {r["resultado"]: r["casos"] for r in self.db.all(queries[0])}
        self.assertEqual(by_result, {"Rechazada": 1})

    def test_131_respaldo_portable_entre_bases(self):
        full_round_trip(self, self.db, self.demo)
        backup, manifest = datos.create_backup(self.db)
        other = Database(f"sqlite:///{(self.root / 'otra.db').as_posix()}")
        report = datos.restore_backup(backup, other)
        self.assertTrue(report["verificado"])
        self.assertEqual(report["filas"], manifest["filas"])
        self.assertEqual(CaseArchive(other).file("RT01", "pdf")[0][:4], b"%PDF")
        other.dispose()

    def test_132_cadena_de_conexion_sin_secretos_en_el_repositorio(self):
        self.assertEqual(normalize_url("postgresql://u:p@h/db?sslmode=require"),
                         "postgresql+psycopg://u:p@h/db?sslmode=require")
        self.assertEqual(normalize_url("postgres://u:p@h/db"), "postgresql+psycopg://u:p@h/db")
        example = (ROOT / ".streamlit" / "secrets.toml.example").read_text(encoding="utf-8")
        self.assertIn("database_url", example)
        self.assertNotIn("p@h", Database("sqlite://").describe())
        for f in [ROOT / ".streamlit" / "secrets.toml.example", *ROOT.glob("*.py"), *(ROOT / "sql").rglob("*.sql")]:
            self.assertNotRegex(f.read_text(encoding="utf-8"), r"postgres(ql)?://\w+:[^@\s]{6,}@", f.name)

    def test_133_recorrido_completo_en_postgresql(self):
        if not PG_URL:
            self.skipTest("PERIOVISION_TEST_PG_URL no definida (se ejecuta en GitHub Actions con PostgreSQL 16)")
        db = Database(fresh_pg_database())
        try:
            self.assertEqual(db.dialect, "postgresql")
            full_round_trip(self, db, self.demo)
            for q in split_sql((SQL_DIR / "03_consultas.sql").read_text(encoding="utf-8")):
                db.all(q)
            with self.assertRaises(IntegrityError):
                db.run("INSERT INTO usuarios (usuario, rol, pwd_iteraciones, pwd_sal, pwd_hash) "
                       "VALUES ('MAYUSCULAS', 'usuario', 600000, 's', 'h')")  # CHECK del formato de usuario
            RESULTS["estres_postgresql"] = stress(db)
            self.assertEqual(RESULTS["estres_postgresql"]["errores"], 0)
        finally:
            db.dispose()

    def test_134_estres_concurrente_sin_errores_ni_perdidas(self):
        UserStore(self.db).create_user("ana.estres", PASSWORD, "usuario", must_change=False, profile=PERFIL)
        result = stress(self.db)
        RESULTS["estres_sqlite"] = result
        self.assertEqual(result["errores"], 0, result["detalle_errores"])
        self.assertEqual(result["eventos_escritos"], result["operaciones"])  # ninguna escritura se pierde
        self.assertLessEqual(result["p95_ms"], 2000)
        with self.assertRaises(AuthError):
            UserStore(self.db).authenticate("ana.estres", "Incorrecta-2026!")

    @classmethod
    def tearDownClass(cls):
        if RESULTS:
            out = ROOT / "evidencias" / "estres.json"
            previous = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
            out.write_text(json.dumps({**previous, **RESULTS, "fecha": time.strftime("%Y-%m-%d %H:%M")},
                                      ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    unittest.main(verbosity=2)
