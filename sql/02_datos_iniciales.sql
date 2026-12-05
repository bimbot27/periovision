-- PerioVision 1.3.0 · Datos iniciales (PostgreSQL y SQLite). Idempotente.
-- El administrador inicial NO se crea aquí: lo crea la aplicación desde los secrets de Streamlit
-- (admin_user, admin_password) con el hash PBKDF2, para que ninguna contraseña quede en un script.

INSERT INTO roles (rol, descripcion) VALUES
    ('administrador', 'Mantenimiento: usuarios, parámetros, modelo, respaldos y auditoría'),
    ('usuario',       'Uso clínico: analizar y validar radiografías, consultar el historial')
ON CONFLICT (rol) DO NOTHING;
