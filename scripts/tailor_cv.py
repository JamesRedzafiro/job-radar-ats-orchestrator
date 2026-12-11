# -*- coding: utf-8 -*-
r"""
tailor_cv.py — Adaptador ATS y Exportador PDF en 2 Segundos para `buscar.trabajo`.

Toma cualquiera de tus 3 plantillas HTML base (`java_backend`, `qa_testing`, `software_freelance`),
inyecta titular objetivo, resumen adaptado o palabras clave ATS sin romper el diseño A4 de 1 página,
y exporta automáticamente el PDF final usando Microsoft Edge / Chrome Headless (0 tokens).

Ejemplos:
  python scripts/tailor_cv.py --track java_backend --company "BCP" --headline "Practicante de Ingeniería de Software — Java & Microservicios" --keywords "Docker, Microservicios, Scrum, APIs REST"
  python scripts/tailor_cv.py --from-vacancy-id 1 --keywords "Spring Security, PostgreSQL"
"""

import argparse
import datetime
import html
import json
import os
import re
import subprocess
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)

DEPT_DIR = Path(__file__).resolve().parent.parent
PROFILE_PATH = DEPT_DIR / "perfil_maestro.json"
VACANCIES_PATH = DEPT_DIR / "vacantes_hoy.json"
TRACKER_PATH = DEPT_DIR / "postulaciones_tracker.json"
OUT_DIR = DEPT_DIR / "output_postulaciones"


import shutil

def find_headless_browser() -> str:
    for cmd in ("chromium", "chromium-browser", "google-chrome", "msedge"):
        found = shutil.which(cmd)
        if found:
            return found
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    raise RuntimeError("No se encontró Microsoft Edge, Google Chrome ni Chromium para exportar el PDF.")


def slugify(text: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9]+", "_", text.strip())
    return clean.strip("_")[:40] or "General"


def inject_customizations(
    base_html: str,
    headline: str = None,
    summary: str = None,
    keywords: str = None,
) -> str:
    out = base_html
    if headline:
        esc_h = html.escape(headline.strip())
        out = re.sub(
            r'(<div class="headline">)(.*?)(</div>)',
            rf"\g<1>{esc_h}\g<3>",
            out,
            count=1,
            flags=re.S,
        )
    if summary:
        esc_s = html.escape(summary.strip())
        out = re.sub(
            r'(<p class="summary">)(.*?)(</p>)',
            rf"\g<1>\n      {esc_s}\n    \g<3>",
            out,
            count=1,
            flags=re.S,
        )
    if keywords:
        esc_k = html.escape(keywords.strip())
        kw_line = f'      <p><strong>Enfoque y Competencias ATS:</strong> {esc_k}</p>\n    </div>'
        out = re.sub(
            r'(\s*</div>\s*</div>\s*<div class="section">\s*<div class="section-title">Experiencia)',
            lambda m: "\n" + kw_line + m.group(1)[m.group(1).find("</div>") + 6 :],
            out,
            count=1,
        )
    return out


def export_html_to_pdf(html_path: Path, pdf_path: Path) -> None:
    browser = find_headless_browser()
    file_uri = html_path.resolve().as_uri()
    cmd = [
        browser,
        "--headless",
        "--disable-gpu",
        "--no-pdf-header-footer",
        f"--print-to-pdf={str(pdf_path.resolve())}",
        file_uri,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
    if not pdf_path.exists() or pdf_path.stat().st_size < 1000:
        raise RuntimeError(f"Error al generar PDF ({proc.returncode}): {proc.stderr[:300]}")


def suggest_ats_keywords(vacancy: dict, profile: dict, track: str) -> str:
    """Extrae keywords ATS relevantes cruzando la vacante con el stack real del candidato."""
    blob = f"{vacancy.get('title', '')} {vacancy.get('description_snippet', '')} {vacancy.get('matchSignals', '')}".lower()
    stack = profile.get("stackTecnico") or {}
    all_skills = (
        stack.get("principal", [])
        + stack.get("testingQA", [])
        + stack.get("pythonIA", [])
        + stack.get("frontendWeb", [])
    )
    catalog = [
        ("Java", r"\bjava\b"),
        ("Spring Boot", r"\bspring(?:\s*boot)?\b"),
        ("APIs REST", r"\bapis?\s*rest\b|\brestful\b|\bbackend\b|\bback[\s-]?end\b"),
        ("SQL / PostgreSQL", r"\bsql\b|\bpostgres(?:ql)?\b|\bbase\s+de\s+datos\b"),
        ("QA & Pruebas de Software", r"\bqa\b|\btesting\b|\btester\b|\bpruebas\b|\bcalidad\b"),
        ("Playwright", r"\bplaywright\b|\bselenium\b|\bautomatizaci[oó]n\s+de\s+pruebas\b"),
        ("JUnit & Mockito", r"\bjunit\b|\bmockito\b|\bpruebas\s+unitarias\b"),
        ("Postman", r"\bpostman\b|\bapis?\b"),
        ("Python", r"\bpython\b|\bfastapi\b"),
        ("Automatización e IA", r"\bia\b|\binteligencia\s+artificial\b|\bautomatizaci[oó]n\b|\bbots?\b|\brpa\b"),
        ("Git & Maven", r"\bgit\b|\bmaven\b|\bci/cd\b"),
        ("HTML5 / CSS3 / JavaScript", r"\bfull[\s-]?stack\b|\bfrontend\b|\bjavascript\b|\bweb\b"),
    ]
    picked = []
    for label, pat in catalog:
        if re.search(pat, blob) and label not in picked:
            picked.append(label)

    # Completar hasta 4-5 keywords con el núcleo del track elegido si hubo pocas señales
    track_defaults = {
        "java_backend": ["Java", "Spring Boot", "APIs REST", "PostgreSQL", "Git"],
        "qa_testing": ["JUnit", "Mockito", "Playwright", "Postman", "SQL"],
        "software_freelance": ["Python", "Java", "APIs REST", "SQL", "Automatización"],
    }
    for kw in track_defaults.get(track, all_skills[:5]):
        if len(picked) >= 5:
            break
        if kw not in picked:
            picked.append(kw)
    return ", ".join(picked[:6])


def sync_tracker(
    company: str,
    title: str,
    url: str,
    pdf_path: Path,
    status: str = "CV generado",
) -> None:
    """Registra o actualiza la postulación en postulaciones_tracker.json."""
    if TRACKER_PATH.exists():
        tracker = json.loads(TRACKER_PATH.read_text(encoding="utf-8"))
    else:
        tracker = {"schemaVersion": "1.0", "evaluatedUrls": [], "applications": []}

    tracker.setdefault("evaluatedUrls", [])
    tracker.setdefault("applications", [])

    rel_cv = str(pdf_path.relative_to(DEPT_DIR)).replace("\\", "/")
    today = datetime.date.today().isoformat()

    if url and url not in tracker["evaluatedUrls"]:
        tracker["evaluatedUrls"].append(url)

    existing = None
    for app in tracker["applications"]:
        if (url and app.get("url") == url) or (
            app.get("company", "").lower() == company.lower()
            and app.get("cv", "") == rel_cv
        ):
            existing = app
            break

    if existing:
        existing["date"] = today
        if title:
            existing["title"] = title
        if url:
            existing["url"] = url
        existing["cv"] = rel_cv
        existing["status"] = status
    else:
        tracker["applications"].append({
            "date": today,
            "company": company,
            "title": title or f"Postulación — {company}",
            "url": url or "",
            "cv": rel_cv,
            "status": status,
        })

    TRACKER_PATH.write_text(json.dumps(tracker, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Camaleón ATS de CV + Exportador PDF en 2s.")
    parser.add_argument(
        "--track",
        choices=["java_backend", "qa_testing", "software_freelance"],
        default="java_backend",
        help="Plantilla base de CV a utilizar",
    )
    parser.add_argument("--from-vacancy-id", type=int, help="Toma empresa, puesto y track automáticamente de vacantes_hoy.json")
    parser.add_argument("--company", default="Postulacion", help="Nombre de la empresa destino para nombrar el archivo")
    parser.add_argument("--headline", help="Titular adaptado al puesto exacto del aviso")
    parser.add_argument("--summary", help="Resumen profesional opcional adaptado a la vacante")
    parser.add_argument("--keywords", help="Palabras clave ATS adicionales separadas por coma (si se omite con --from-vacancy-id, se sugieren automáticamente)")
    parser.add_argument("--status", default="CV generado", help="Estado a registrar en postulaciones_tracker.json")
    parser.add_argument("--no-track", action="store_true", help="No actualizar postulaciones_tracker.json")
    args = parser.parse_args()

    profile = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    track = args.track
    company = args.company
    headline = args.headline
    keywords = args.keywords
    vacancy_title = ""
    vacancy_url = ""

    if args.from_vacancy_id is not None:
        if not VACANCIES_PATH.exists():
            raise FileNotFoundError("No existe vacantes_hoy.json. Ejecuta primero python scripts/scan_jobs.py")
        vdata = json.loads(VACANCIES_PATH.read_text(encoding="utf-8")).get("vacancies", [])
        match = next((v for v in vdata if v.get("id") == args.from_vacancy_id), None)
        if not match:
            raise KeyError(f"No se encontró el ID #{args.from_vacancy_id} en vacantes_hoy.json")
        track = match.get("recommendedCv") or track
        company = match.get("company") or company
        vacancy_title = match.get("title") or ""
        vacancy_url = match.get("url") or ""
        if not headline:
            headline = f"{vacancy_title} — Ingeniería de Software (UTP)"
        if not keywords:
            keywords = suggest_ats_keywords(match, profile, track)

    cv_info = profile["cvsDisponibles"][track]
    base_html_path = Path(cv_info["html"])
    if not base_html_path.exists():
        raise FileNotFoundError(f"Plantilla base no encontrada: {base_html_path}")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tag = slugify(company)
    out_html = OUT_DIR / f"James_Pinas_CV_{tag}.html"
    out_pdf = OUT_DIR / f"James_Pinas_CV_{tag}.pdf"

    tailored = inject_customizations(
        base_html=base_html_path.read_text(encoding="utf-8"),
        headline=headline,
        summary=args.summary,
        keywords=keywords,
    )
    out_html.write_text(tailored, encoding="utf-8")
    export_html_to_pdf(out_html, out_pdf)

    if not args.no_track:
        sync_tracker(
            company=company,
            title=vacancy_title or headline or f"Postulación — {company}",
            url=vacancy_url,
            pdf_path=out_pdf,
            status=args.status,
        )

    size_kb = round(out_pdf.stat().st_size / 1024, 1)
    print(f"[OK] CV adaptado ({track}) exportado en 1 página A4:")
    print(f"  - HTML: {out_html}")
    print(f"  - PDF : {out_pdf} ({size_kb} KB)")
    if keywords:
        print(f"  - ATS : {keywords}")
    if not args.no_track:
        print(f"  - Tracker sincronizado ({args.status}): {TRACKER_PATH}")


if __name__ == "__main__":
    main()
