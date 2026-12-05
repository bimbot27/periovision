-- PerioVision 1.3.0 · Consultas de seguimiento (PostgreSQL y SQLite)
-- Sirven al administrador y al informe del proyecto. La prueba 130 ejecuta cada una contra la base.
-- Separadas por ';'. Sin parámetros: solo lectura.

-- Q1. Casos validados por resultado
SELECT resultado, COUNT(*) AS casos
FROM casos
GROUP BY resultado
ORDER BY casos DESC;

-- Q2. Hallazgos confirmados por clase y confianza media
SELECT clase, COUNT(*) AS hallazgos, ROUND(AVG(confianza) * 100, 1) AS confianza_media_pct
FROM hallazgos
GROUP BY clase
ORDER BY hallazgos DESC;

-- Q3. Actividad de cada profesional (casos y última validación registrada)
SELECT u.usuario, u.rol, COUNT(c.codigo_caso) AS casos, MAX(c.registrado_utc) AS ultimo_registro
FROM usuarios u
LEFT JOIN casos c ON c.usuario = u.usuario
GROUP BY u.usuario, u.rol
ORDER BY casos DESC, u.usuario;

-- Q4. Casos revalidados (actualizados después de su primer registro)
SELECT codigo_caso, resultado, registrado_utc, actualizado_utc
FROM casos
WHERE actualizado_utc IS NOT NULL
ORDER BY actualizado_utc DESC;

-- Q5. Eventos de seguridad: accesos fallidos y bloqueos por usuario
SELECT usuario, evento, COUNT(*) AS veces
FROM auditoria
WHERE evento IN ('acceso_fallido', 'cuenta_bloqueada', 'acceso_bloqueado')
GROUP BY usuario, evento
ORDER BY veces DESC;

-- Q6. Cuentas bloqueadas o con cambio de contraseña pendiente
SELECT usuario, rol, intentos_fallidos, bloqueado_hasta, debe_cambiar
FROM usuarios
WHERE bloqueado_hasta IS NOT NULL OR debe_cambiar = TRUE
ORDER BY usuario;

-- Q7. Volumen almacenado por caso (bytes de PDF e imagen)
SELECT codigo_caso, LENGTH(informe_pdf) AS bytes_pdf, LENGTH(imagen_anotada) AS bytes_imagen
FROM casos
ORDER BY LENGTH(informe_pdf) + LENGTH(imagen_anotada) DESC;
