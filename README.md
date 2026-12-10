# Job Radar & ATS CV Orchestrator

Sistema de automatización en **Python** diseñado bajo una arquitectura híbrida (**código determinista + agentes de IA**) para optimizar la búsqueda laboral y la adaptación de CVs a filtros ATS, evitando el consumo innecesario de tokens en navegación repetitiva.

---

## Problema que resuelve

Delegar a un agente con navegador toda la búsqueda de vacantes y reescritura completa de CVs desde cero es lento, costoso en tokens y suele romper el formato A4 del documento.

Este proyecto separa el flujo en **3 fases deterministas**:

1. **Radar Silencioso (`scripts/scan_jobs.py`):** Script en Python (0 tokens) que filtra vacantes según `perfil_maestro.json`, descarta puestos fuera de nivel (Senior/Lead o requisitos excluyentes), calcula un porcentaje de match y genera un reporte en Markdown y JSON (`vacantes_hoy.md`, `vacantes_hoy.json`).
2. **Adaptación ATS Instantánea (`scripts/tailor_cv.py`):** Inyecta titular, resumen o palabras clave ATS sobre una plantilla HTML A4 fija (`perfil_candidato/cv/*.html`) y exporta el PDF final en ~2 segundos usando Edge/Chrome Headless.
3. **Postulación Controlada:** Deja únicamente la revisión final y el envío por lotes de las vacantes aprobadas por el usuario.

---

## Requisitos

* **Python 3.10+**
* **Microsoft Edge** o **Google Chrome** (para exportación headless a PDF)

---

## Inicio Rápido

### 1. Clonar el repositorio

```bash
git clone https://github.com/JamesRedzafiro/job-radar-ats-orchestrator.git
cd job-radar-ats-orchestrator
```

### 2. Configurar tu perfil local

1. Copia `perfil_maestro.example.json` a `perfil_maestro.json` y completa tus datos y rutas locales.
2. Crea tu plantilla HTML en `perfil_candidato/cv/` tomando como base `perfil_candidato/cv/cv_ejemplo.html`.

*(Por seguridad, `perfil_maestro.json`, los PDFs reales y el historial de postulaciones están excluidos en `.gitignore`).*

### 3. Ejecutar el Radar y Adaptador ATS

```bash
# Fase 1: Escanear y filtrar vacantes
python scripts/scan_jobs.py

# Fase 2: Adaptar CV por ID de vacante y exportar PDF A4
python scripts/tailor_cv.py --from-vacancy-id 1 --keywords "Java, Spring Boot, PostgreSQL"
```

---

## Estructura del Proyecto

```text
job-radar-ats-orchestrator/
├── .gitignore                        # Excluye datos personales, PDFs e historial
├── README.md                         # Documentación y arquitectura
├── perfil_maestro.example.json       # Plantilla de configuración del candidato
├── perfil_candidato/
│   └── cv/
│       └── cv_ejemplo.html           # Plantilla HTML A4 compatible con tailor_cv.py
└── scripts/
    ├── scan_jobs.py                  # Radar y filtrado determinista de vacantes
    └── tailor_cv.py                  # Inyección de keywords ATS y exportador PDF
```
