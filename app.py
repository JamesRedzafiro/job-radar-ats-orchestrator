import json
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"

app = FastAPI(title="Job Radar & ATS CV Orchestrator")


class ExternalLink(BaseModel):
    tipo: str
    url: str


class PerfilPayload(BaseModel):
    nombre: str
    edad: Optional[int] = None
    distrito: str = "Lima"
    carrera: str
    estadoAcademico: str = "Egresado"
    cicloActual: Optional[str] = None
    correo: str = ""
    telefono: str = ""
    linkedin: str = ""
    portafolios: List[ExternalLink] = []
    tiposContrato: List[str] = []
    sectores: List[str] = []
    modalidades: List[str] = []
    habilidades: List[str] = []
    maxExperienciaAnios: int = 2
    excluirPalabras: List[str] = []


def build_queries_from_profile(profile: dict) -> List[str]:
    cand = profile.get("candidato") or {}
    carrera = (cand.get("carrera") or "").strip()
    contratos = cand.get("tiposContratoAceptados") or []
    skills = (profile.get("stackTecnico") or {}).get("principal") or []

    queries = []
    if carrera:
        if any("Prácticas" in c for c in contratos):
            queries.append(f"Practicante {carrera}")
        if any(c in ("Junior / Trainee", "Semi Senior", "Senior", "Lead") for c in contratos) or not queries:
            queries.append(carrera)
    for skill in skills[:2]:
        if carrera:
            queries.append(f"{carrera} {skill}")
        else:
            queries.append(skill)
    return queries[:4] if queries else ["Practicante"]


@app.get("/")
def home():
    vacantes_html = ROOT / "vacantes_hoy.html"
    if vacantes_html.exists():
        return FileResponse(vacantes_html)
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/perfil")
def editar_perfil():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/vacantes")
def ver_vacantes():
    vacantes_html = ROOT / "vacantes_hoy.html"
    if not vacantes_html.exists():
        return HTMLResponse("<h3>Aún no se ha generado vacantes_hoy.html. <a href='/perfil'>Configura tu perfil y busca vacantes</a>.</h3>", status_code=404)
    return FileResponse(vacantes_html)


@app.post("/api/perfil")
def guardar_perfil(payload: PerfilPayload):
    es_estudiante = payload.estadoAcademico.lower() == "estudiante"
    estado_texto = (
        f"Estudiante ({payload.cicloActual})" if es_estudiante and payload.cicloActual else payload.estadoAcademico
    )

    links = {}
    if payload.linkedin:
        links["linkedin"] = payload.linkedin
    if payload.portafolios:
        links["externos"] = [p.model_dump() for p in payload.portafolios if p.url.strip()]

    perfil = {
        "candidato": {
            "nombre": payload.nombre,
            "edad": payload.edad,
            "carrera": payload.carrera,
            "estadoAcademico": estado_texto,
            "ubicacion": f"{payload.distrito}, Perú",
            "correo": payload.correo,
            "telefono": payload.telefono,
            "modalidadesAceptadas": payload.modalidades,
            "sectoresAceptados": payload.sectores,
            "tiposContratoAceptados": payload.tiposContrato,
            "links": links,
        },
        "stackTecnico": {
            "principal": payload.habilidades,
            "testingQA": [],
            "pythonIA": [],
            "frontendWeb": [],
        },
        "filtrosDescarte": {
            "maxExperienciaExigidaAnios": payload.maxExperienciaAnios,
            "excluirRequiereEgresadoOBachiller": es_estudiante,
            "excluirPalabrasClave": payload.excluirPalabras,
        },
        "cvsDisponibles": {
            "general": {
                "pdf": "perfil_candidato/cv/cv_ejemplo.pdf",
                "html": "perfil_candidato/cv/cv_ejemplo.html",
                "idealPara": payload.tiposContrato,
            }
        },
    }

    target = ROOT / "perfil_maestro.json"
    target.write_text(json.dumps(perfil, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "archivo": target.name}


@app.get("/api/scan/stream")
def ejecutar_scan_stream():
    def event_stream():
        def send(event: str, data: dict) -> str:
            return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

        profile_path = ROOT / "perfil_maestro.json"
        if not profile_path.exists():
            yield send("error_msg", {"message": "Primero guarda tu perfil antes de buscar vacantes."})
            return

        profile = json.loads(profile_path.read_text(encoding="utf-8"))
        queries = build_queries_from_profile(profile)
        yield send("progress", {"step": "init", "message": "Iniciando búsqueda de vacantes...", "found": 0})
        yield send("progress", {"step": "query", "message": f"Consultando portales para: {', '.join(queries)}...", "found": 0})

        cmd = [sys.executable, "-u", str(ROOT / "scripts" / "scan_jobs.py"), "--queries", *queries]
        proc = subprocess.Popen(
            cmd,
            cwd=str(ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

        found_count = 0
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                clean = line.strip()
                if "Escaneo paralelo completado" in clean:
                    yield send("progress", {"step": "filtering", "message": "Ofertas recopiladas. Filtrando según tu perfil...", "found": found_count})
                elif clean.startswith("#"):
                    found_count += 1
                    title_part = clean.split("]", 1)[-1].strip() if "]" in clean else clean
                    yield send("progress", {"step": "match", "message": f"Encontrada #{found_count}: {title_part}", "found": found_count})

            proc.wait(timeout=120)
        except Exception:
            proc.kill()
            yield send("error_msg", {"message": "El escaneo tardó demasiado o fue interrumpido."})
            return

        out_json = ROOT / "vacantes_hoy.json"
        total_raw, total_qual = 0, found_count
        if proc.returncode == 0 and out_json.exists():
            report = json.loads(out_json.read_text(encoding="utf-8"))
            total_raw = report.get("totalRawFetched", 0)
            total_qual = report.get("totalQualified", 0)

        if proc.returncode == 0:
            yield send("done", {
                "totalRawFetched": total_raw,
                "totalQualified": total_qual,
                "hasReport": (ROOT / "vacantes_hoy.html").exists(),
            })
        else:
            yield send("error_msg", {"message": "No se pudo completar el escaneo."})

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.post("/api/scan")
def ejecutar_scan():
    profile_path = ROOT / "perfil_maestro.json"
    if not profile_path.exists():
        return {"ok": False, "returncode": 1, "stdout": "", "stderr": "Primero guarda tu perfil antes de ejecutar el Radar."}

    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    queries = build_queries_from_profile(profile)
    cmd = [sys.executable, str(ROOT / "scripts" / "scan_jobs.py"), "--queries", *queries]

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        summary = {"totalRawFetched": 0, "totalQualified": 0}
        out_json = ROOT / "vacantes_hoy.json"
        if proc.returncode == 0 and out_json.exists():
            report = json.loads(out_json.read_text(encoding="utf-8"))
            summary["totalRawFetched"] = report.get("totalRawFetched", 0)
            summary["totalQualified"] = report.get("totalQualified", 0)

        return {
            "ok": proc.returncode == 0,
            "queries": queries,
            "hasReport": (ROOT / "vacantes_hoy.html").exists(),
            **summary,
            "error": "" if proc.returncode == 0 else "Ocurrió un error al ejecutar el escaneo.",
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "queries": queries,
            "hasReport": (ROOT / "vacantes_hoy.html").exists(),
            "error": "El escaneo tardó más de lo esperado. Intenta nuevamente con menos palabras clave.",
        }
    except Exception:
        return {"ok": False, "error": "No se pudo completar el escaneo."}
