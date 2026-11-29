# Informe de revisión SQA final · PerioVision 1.2.1

- **Fecha de la medición final:** 29/11/2026
- **Compara con:** revisión SQA del 08/11/2026 sobre la versión 1.2.0 (`revision_sqa.md`)
- **Herramientas:** ruff 0.17.4, radon 6.0.1, coverage 7.17.2, pip-audit 2.10.1 y `ejecutar_pruebas_qa.py`
- **Dictamen:** metas del plan de calidad cumplidas. Siguen abiertos la deuda técnica DT-01 a DT-03, la confirmación de la rotación de la clave de Roboflow (R11) y las firmas de las actas SQA.

## Metas del plan de calidad: 08/11 frente a la medición final

| Meta | Valor esperado | 08/11 (1.2.0) | 29/11 (1.2.1) | Estado |
|---|---|---|---|---|
| Cobertura de requisitos (RF y RNF con prueba o pendiente explícito) | 100 % | 20/20 | 20/20 | Cumple |
| Pruebas automatizadas aprobadas | 100 % | 121/121 | 125/125 | Cumple |
| Criterios de aceptación aprobados por el cliente | 100 % | Sin acta | 9/9 (acta del 24/11/2026) | Cumple |
| Avisos de análisis estático (ruff E, F, W, B, S)¹ | 0 | 13 (2 de seguridad) | 0 | Cumple |
| Complejidad ciclomática promedio | ≤ B | B (5,4); 1 función E | B (5,3); 0 funciones E | Cumple |
| Cobertura de código, siete módulos del producto | ≥ 70 % | 75 % | 76 % | Cumple |
| Defectos abiertos por KLOC | ≤ 1 | 0 | 0 (8 encontrados y corregidos en 2,19 KLOC) | Cumple |
| Latencia p95: inferencia · flujo de carga a visualización | ≤ 100 ms · ≤ 3 s | 43,1 ms · 57,5 ms | Pruebas 83–86 aprobadas | Cumple |
| Vulnerabilidades conocidas en dependencias | 0 | 0 | 0² | Cumple |
| No conformidades SQA abiertas | 0 | 14 detectadas; 0 al cierre | 0 | Cumple |

¹ No se cuentan las reglas que solo revisan formato: E501 (largo de línea), E701/E702 (varias sentencias en una línea) y E731 (lambda asignada). Los 13 avisos del 08/11 venían todos de las demás reglas.
² pip-audit no puede auditar torch y torchvision en su versión CPU, porque no se publican en PyPI.

## Comandos usados

```bash
ruff check --select E,F,W,B,S --ignore E501,E701,E702,E731 app.py core.py auth.py informe.py evaluacion.py datos.py metrics_csv.py crear_usuarios.py ejecutar_pruebas_qa.py
radon cc -a -s <mismos módulos>
coverage run --source=. --omit="pruebas/*,.venv/*,crear_usuarios.py,calcular_indicadores.py" ejecutar_pruebas_qa.py s15_final
coverage report --include="app.py,auth.py,core.py,datos.py,evaluacion.py,informe.py,metrics_csv.py"
pip-audit -r requirements.txt
```

Evidencias generadas: `log_pruebas_QA_s15_final_20261129_095827.txt` y `cobertura_s15.json`.

## Seguimiento de la revisión del 08/11

| Elemento | Estado al 29/11/2026 |
|---|---|
| DT-01 `app.py` concentra las vistas (`users_page` D 30, `data_page` D 22) | Abierta |
| DT-02 Cobertura de `app.py` (57 %) | Abierta; subió de 55 % a 57 % |
| DT-03 `compute_metrics` D (29) | Abierta |
| R11 Clave de Roboflow en el notebook | Por confirmar: el responsable debe registrar la fecha de rotación |
| Firmas del acta SQA (QA, integración, coordinación) | Pendientes |
