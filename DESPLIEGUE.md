# Despliegue en Streamlit Community Cloud con PostgreSQL (Neon)

PerioVision 1.3.0 se publica desde el repositorio `bimbot27/periovision` en Streamlit Community Cloud y guarda sus datos en una base PostgreSQL gestionada en Neon. Esta guía documenta cómo se hizo y cómo repetirlo con otra cuenta.

> **Alcance.** Es una demostración técnica con datos de ejemplo. No cargues radiografías de pacientes reales en la nube sin la autorización del cliente y el protocolo de datos (RNF10).

## 1. Crear la base de datos en Neon

1. Entra a [neon.tech](https://neon.tech) con tu cuenta de GitHub y crea un proyecto (por ejemplo, `periovision`, región más cercana a Lima: `AWS us-east-1` o `sa-east-1`).
2. En **Connection Details** elige la base `neondb` (o crea `periovision`) y copia la **Connection string**. Tiene esta forma:

   ```
   postgresql://USUARIO:CLAVE@ep-XXXX.REGION.aws.neon.tech/neondb?sslmode=require
   ```

3. No hace falta crear tablas a mano: la app ejecuta `sql/postgresql/01_esquema.sql` y `sql/02_datos_iniciales.sql` al iniciar. Ambos scripts son idempotentes (no borran datos). Si prefieres crearlas antes, pega esos dos scripts en el **SQL Editor** de Neon.

La cadena de conexión es un secreto: nunca la subas al repositorio ni la pegues en un informe.

## 2. Publicar los pesos del modelo

`best.pt` está en el repositorio (cambio CC-S3-06). Alternativa: súbelo a un almacenamiento con enlace privado y ponlo en los secrets (`model_url` y `model_sha256`); la app lo descarga una vez y lo descarta si la huella no coincide.

Huella SHA-256 de `best.pt` (versión actual):

```
0ddce02e5149067d01464c4ee611e2fb6beb87f2f4a9f23934822da76b355eaa
```

## 3. Crear la app

1. Entra a [share.streamlit.io](https://share.streamlit.io) con tu cuenta de GitHub.
2. **Create app** › repositorio `periovision`, rama `main`, archivo `app.py`.
3. **Advanced settings** › Python **3.12**.

Streamlit Cloud instala `packages.txt` (librerías del sistema para OpenCV) y `requirements.txt` (versiones fijadas; PyTorch solo CPU; SQLAlchemy y psycopg para PostgreSQL).

## 4. Configurar los secrets

En **App settings › Secrets**, pega el contenido de `.streamlit/secrets.toml.example` con valores reales:

```toml
[periovision]
database_url = "<Connection string de Neon>"
admin_user = "admin"
admin_password = "<clave inicial segura>"
model_url = "<enlace privado a best.pt>"          # solo si best.pt no está en el repositorio
model_sha256 = "0ddce02e5149067d01464c4ee611e2fb6beb87f2f4a9f23934822da76b355eaa"
```

Guarda los secrets: la app se reinicia sola. El administrador inicial se crea solo si la tabla `usuarios` está vacía y debe cambiar la clave al entrar. En **Estado del sistema** se ve el motor de base de datos en uso (por ejemplo, `PostgreSQL ep-xxxx.../neondb`).

Sin `database_url` la app funciona con SQLite local, pero en Streamlit Cloud ese archivo se borra en cada reinicio.

### Quién puede abrir la app

En **App settings › Sharing**:

- **Para la sustentación:** agrega como espectadores los correos del docente y del cliente, o activa "This app is public".
- Por la licencia AGPL-3.0 de Ultralytics, cualquier usuario de la app puede pedir el código fuente; la app muestra ese aviso en la pantalla de acceso y el repositorio es público.

## 5. Validar el despliegue

1. La app abre y muestra el acceso con `periovision-1.3.0` y el aviso de licencia AGPL-3.0.
2. El administrador entra, cambia la clave y ve **Estado del sistema** con el modelo Activo y la base PostgreSQL.
3. **Modelo y calibración › Verificar modelo** muestra las cuatro clases.
4. Crea un usuario con COP, entra con él, analiza `ejemplos/radiografia_ejemplo.jpg`, registra la revisión y descarga el PDF.
5. **Reinicia la app** (App settings › Reboot) y comprueba que el usuario y el caso siguen en el **Historial**: los datos persisten en Neon.
6. En el **SQL Editor** de Neon ejecuta las consultas de `sql/03_consultas.sql` para ver los casos, hallazgos y eventos registrados.
7. **Pruebas QA › Ejecutar pruebas** da APTA. Descarga un respaldo desde **Respaldos**.

## Pruebas contra PostgreSQL

GitHub Actions levanta un servicio PostgreSQL 16 en cada `push` y ejecuta las pruebas 133 (recorrido completo) y 134 (estrés) contra él. En local:

```powershell
$env:PERIOVISION_TEST_PG_URL = "postgresql://postgres:CLAVE@localhost:5432/postgres"
.venv\Scripts\python.exe -m unittest pruebas.test_base_datos -v
```

## Volver a una versión anterior

```bash
git checkout v1.2.1     # última versión con archivos JSON
git checkout main       # versión vigente
```
