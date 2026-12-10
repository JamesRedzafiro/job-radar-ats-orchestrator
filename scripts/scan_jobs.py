# -*- coding: utf-8 -*-
r"""
scan_jobs.py — Radar Silencioso 0-Tokens de Vacantes para `buscar.trabajo`.

Consulta fuentes públicas ligeras por HTTP (LinkedIn Guest Jobs Perú + GetOnBoard API LatAm/Remoto)
sin abrir el subagente browser, filtra contra `perfil_maestro.json` y `postulaciones_tracker.json`,
calcula el % de ajuste y recomienda cuál de tus 3 CVs usar.

Uso:
  python scripts/scan_jobs.py
  python scripts/scan_jobs.py --queries "Practicante Java" "Practicante QA" "Junior Java" --days 7
"""

import argparse
import datetime
import html as pyhtml
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from lxml import html as lhtml

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)

DEPT_DIR = Path(__file__).resolve().parent.parent
PROFILE_PATH = DEPT_DIR / "perfil_maestro.json"
TRACKER_PATH = DEPT_DIR / "postulaciones_tracker.json"
OUT_JSON = DEPT_DIR / "vacantes_hoy.json"
OUT_MD = DEPT_DIR / "vacantes_hoy.md"
OUT_HTML = DEPT_DIR / "vacantes_hoy.html"

DEFAULT_QUERIES = [
    "Practicante Java",
    "Practicante Ingenieria de Software",
    "Practicante QA",
    "Java Spring Boot Junior",
    "Practicante de Sistemas",
    "Desarrollador Software Junior",
    "QA Automation Trainee",
    "Practicante Transformacion Digital",
]

PUBLIC_SECTOR_HINTS = (
    "ministerio", "sunarp", "sunat", "onp", "reniec", "poder judicial",
    "municipalidad", "osiptel", "osinergmin", "sbs", "indecopi", "contralor",
    "essalud", "serfor", "senamhi", "servir", "minam", "minsa", "minedu",
    "mtc", "produce", "midis", "activos mineros", "corpac", "sedapal",
    "banco de la nacion", "cofopri", "susalud", "sunafil", "oefa",
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es-PE,es;q=0.9,en;q=0.8",
}


def http_get(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def normalize_url(url: str) -> str:
    if not url:
        return ""
    parsed = urllib.parse.urlsplit(url.strip())
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", ""))


def fetch_linkedin_guest(query: str, location: str = "Peru", days: int = 7) -> list:
    seconds = max(86400, days * 86400)
    params = urllib.parse.urlencode({
        "keywords": query,
        "location": location,
        "geoId": "102927786",  # GeoID oficial de Perú en LinkedIn
        "f_TPR": f"r{seconds}",
        "start": 0,
    })
    url = f"https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?{params}"
    jobs = []
    try:
        raw = http_get(url)
        if not raw.strip():
            return jobs
        doc = lhtml.fromstring(raw)
        for card in doc.xpath("//li"):
            title_el = card.xpath(".//h3[contains(@class,'base-search-card__title')]")
            comp_el = card.xpath(".//h4[contains(@class,'base-search-card__subtitle')]")
            loc_el = card.xpath(".//span[contains(@class,'job-search-card__location')]")
            link_el = card.xpath(".//a[contains(@class,'base-card__full-link')]/@href")
            date_el = card.xpath(".//time/@datetime")
            if not title_el or not link_el:
                continue
            jobs.append({
                "source": "LinkedIn Perú",
                "query": query,
                "title": " ".join(title_el[0].text_content().split()),
                "company": " ".join(comp_el[0].text_content().split()) if comp_el else "Empresa en LinkedIn",
                "location": " ".join(loc_el[0].text_content().split()) if loc_el else location,
                "date": date_el[0].strip() if date_el else "",
                "url": normalize_url(link_el[0]),
            })
    except Exception as exc:
        print(f"  [Aviso LinkedIn '{query}']: {exc}")
    return jobs


def fetch_getonboard(query: str) -> list:
    params = urllib.parse.urlencode({"query": query, "per_page": 15, "page": 1})
    url = f"https://www.getonbrd.com/api/v0/search/jobs?{params}"
    jobs = []
    try:
        raw = http_get(url)
        payload = json.loads(raw)
        for item in payload.get("data", []):
            attrs = item.get("attributes") or {}
            seniority = str((attrs.get("seniority") or {}).get("data", {}).get("id", ""))
            remote = bool(attrs.get("remote"))
            countries = " ".join(str(x) for x in (attrs.get("countries") or []))
            if not remote and "peru" not in countries.lower() and "perú" not in countries.lower():
                continue
            title = attrs.get("title") or ""
            comp = ((attrs.get("company") or {}).get("data") or {}).get("attributes", {}).get("name") or "Tech LatAm"
            link = (item.get("links") or {}).get("public_url") or ""
            jobs.append({
                "source": "GetOnBoard",
                "query": query,
                "title": title.strip(),
                "company": comp,
                "location": "Remoto LatAm" if remote else (countries or "Perú"),
                "date": str(attrs.get("published_at") or "")[:10],
                "seniority_hint": seniority,
                "description_snippet": re.sub(r"<[^>]+>", " ", str(attrs.get("description") or ""))[:500],
                "url": normalize_url(link),
            })
    except Exception as exc:
        print(f"  [Aviso GetOnBoard '{query}']: {exc}")
    return jobs


def fetch_practicas_pe() -> list:
    """Consulta categorías tech vigentes en practicas.pe (incluye Estado y empresas locales)."""
    urls = [
        "https://www.practicas.pe/pre-profesional-de-ingenieria-de-software-115.html",
        "https://www.practicas.pe/pre-profesional-de-ingenieria-de-sistemas-18.html",
        "https://www.practicas.pe/pre-profesional-de-informatica-11.html",
        "https://www.practicas.pe/pre-profesional-de-computacion-12.html",
    ]
    jobs = []
    seen = set()
    for url in urls:
        try:
            raw = http_get(url)
            doc = lhtml.fromstring(raw)
            for a in doc.xpath("//a[starts-with(@href, 'https://www.practicas.pe/oferta-')]"):
                title = " ".join(a.text_content().split())
                href = normalize_url(a.get("href", ""))
                if not title or title.lower().startswith("más informaci") or not href or href in seen:
                    continue
                parent = a.getparent().getparent()
                ptxt = " ".join(parent.text_content().split()) if parent is not None else ""
                low = ptxt.lower()
                if any(bad in low for bad in ("concluido", "finaliz", "vencid", "cerrad")):
                    continue
                if "lima" not in href.lower() and "lima" not in low and "remoto" not in low and "callao" not in low:
                    continue
                seen.add(href)
                comp_match = re.search(r"Entidad:\s*(.+?)\s*Se requiere:", ptxt, re.IGNORECASE)
                company = comp_match.group(1).strip() if comp_match else "Entidad en Practicas.pe"
                jobs.append({
                    "source": "Practicas.pe",
                    "query": "practicas.pe",
                    "title": re.sub(r"^Convocatoria para\s+", "", title, flags=re.IGNORECASE).strip(),
                    "company": company,
                    "location": "Lima, Perú",
                    "date": "",
                    "description_snippet": ptxt[:400],
                    "url": href,
                })
        except Exception as exc:
            print(f"  [Aviso Practicas.pe '{url.split('/')[-1]}']: {exc}")
    return jobs


def fetch_convocatorias_trabajo() -> list:
    """Consulta convocatorias vigentes (Estado/SERVIR + corporativas) en convocatoriasdetrabajo.com."""
    url = "https://www.convocatoriasdetrabajo.com/practicas-profesionales-preprofesionales.html"
    jobs = []
    seen = set()
    tech_terms = ("sistema", "software", "inform", "computa", "tecnolog", "datos", "ti ", "soporte", "digital", "ciberseguridad")
    try:
        raw = http_get(url)
        doc = lhtml.fromstring(raw)
        for a in doc.xpath("//a[@href]"):
            href = normalize_url(a.get("href", ""))
            if not href or href in seen or "practicas.pe/convocatoria-" not in href:
                continue
            parent = a.getparent().getparent()
            ptxt = " ".join(parent.text_content().split()) if parent is not None else ""
            low = ptxt.lower()
            if not any(t in low for t in tech_terms):
                continue
            if "lima" not in low and "nacional" not in low and "remoto" not in low:
                continue
            seen.add(href)
            # Extract company and modality from slug/card text
            slug_name = href.split("/")[-1].replace("convocatoria-", "").replace(".html", "")
            comp_guess = slug_name.split("-diciembre-")[0].split("-noviembre-")[0].replace("practicas-profesionales-", "").replace("practicas-pre-y-profesionales-", "").replace("-", " ").title()
            mod = "Prácticas Profesionales" if "VACANTES PROFESIONAL" in ptxt else "Prácticas Pre/Profesionales"
            deadline_m = re.search(r"Finaliza el\s+(\d{2}/\d{2}/\d{4})", ptxt)
            jobs.append({
                "source": "ConvocatoriasDeTrabajo",
                "query": "sector-publico-practicas",
                "title": f"{mod} — {comp_guess}",
                "company": comp_guess,
                "location": "Lima, Perú",
                "date": deadline_m.group(1) if deadline_m else "",
                "description_snippet": ptxt[:450],
                "url": href,
            })
    except Exception as exc:
        print(f"  [Aviso ConvocatoriasDeTrabajo]: {exc}")
    return jobs


def fetch_computrabajo() -> list:
    """Consulta vacantes en Lima en pe.computrabajo.com orientadas a Sistemas/Software/QA/Java."""
    slugs = [
        "practicante-sistemas",
        "practicante-software",
        "practicante-qa",
        "desarrollador-java-junior",
    ]
    jobs = []
    seen = set()
    for slug in slugs:
        url = f"https://pe.computrabajo.com/trabajo-de-{slug}-en-lima"
        try:
            raw = http_get(url)
            doc = lhtml.fromstring(raw)
            for card in doc.xpath("//article[contains(@class,'box_offer')]"):
                title_el = card.xpath(".//a[contains(@class,'js-o-link')]")
                if not title_el:
                    continue
                title = " ".join(title_el[0].text_content().split())
                rel_href = (title_el[0].get("href") or "").split("#")[0]
                full_url = normalize_url(f"https://pe.computrabajo.com{rel_href}" if rel_href.startswith("/") else rel_href)
                if not full_url or full_url in seen:
                    continue
                seen.add(full_url)
                p_list = card.xpath(".//p[contains(@class,'fs16')]")
                comp = " ".join(p_list[0].text_content().split()) if len(p_list) >= 1 else "Empresa en Computrabajo"
                comp = re.sub(r"^\d+,\d+\s+", "", comp).strip()
                loc = " ".join(p_list[1].text_content().split()) if len(p_list) >= 2 else "Lima, Perú"
                date_el = card.xpath(".//p[contains(@class,'fs13')]")
                date_s = " ".join(date_el[0].text_content().split()) if date_el else ""
                jobs.append({
                    "source": "Computrabajo Perú",
                    "query": slug,
                    "title": title,
                    "company": comp,
                    "location": loc,
                    "date": date_s,
                    "description_snippet": f"{title} {comp} {loc}",
                    "url": full_url,
                })
        except Exception as exc:
            print(f"  [Aviso Computrabajo '{slug}']: {exc}")
    return jobs


def _word_hits(patterns: list[tuple[str, str]], text: str) -> list[str]:
    """Retorna etiquetas cuyas regex con límites de palabra coinciden en text."""
    hits = []
    for label, pat in patterns:
        if re.search(pat, text):
            hits.append(label)
    return hits


JAVA_BACKEND_PATTERNS = [
    ("java", r"\bjava\b"),
    ("spring", r"\bspring(?:\s*boot)?\b"),
    ("backend", r"\bback[\s-]?end\b"),
    ("sql", r"\bsql\b"),
    ("postgresql", r"\bpostgres(?:ql)?\b"),
    ("microservicios", r"\bmicroservicios?\b"),
    ("apis rest", r"\bapis?\s*rest\b|\brestful\b"),
    ("maven", r"\bmaven\b"),
]

QA_TESTING_PATTERNS = [
    ("qa", r"\bqa\b"),
    ("calidad de software", r"\bcalidad\s+de\s+software\b|\baseguramiento\s+de\s+calidad\b"),
    ("testing", r"\btesting\b|\btester\b"),
    ("pruebas de software", r"\bpruebas\s+(?:de\s+software|funcionales|automatizadas|unitarias|qa)\b|\bcasos\s+de\s+prueba\b"),
    ("playwright", r"\bplaywright\b"),
    ("selenium", r"\bselenium\b"),
    ("junit", r"\bjunit\b|\bmockito\b|\bpostman\b"),
    ("automatización qa", r"\bautomatizaci[oó]n\s+de\s+pruebas\b|\bqa\s+automation\b"),
]

SOFTWARE_GENERAL_PATTERNS = [
    ("python", r"\bpython\b"),
    ("fastapi", r"\bfastapi\b"),
    ("ia", r"\b(?:ia|inteligencia\s+artificial|llm|bots?)\b"),
    ("automatización", r"\bautomatizaci[oó]n\b|\brpa\b"),
    ("fullstack", r"\bfull[\s-]?stack\b"),
    ("software", r"\bsoftware\b"),
    ("desarrollo", r"\bdesarroll(?:o|ador)\b|\bprogramaci[oó]n\b|\bprogramador\b"),
    ("sistemas", r"\bsistemas?\b"),
    ("ti", r"\bti\b|\btecnolog[ií]as?\s+de\s+(?:la\s+)?informaci[oó]n\b"),
    ("datos", r"\b(?:an[aá]lisis\s+de\s+datos|data|business\s+intelligence|bi)\b"),
    ("informática", r"\binform[aá]tic[ao]\b|\bcomputaci[oó]n\b"),
    ("ciberseguridad", r"\bciberseguridad\b|\bseguridad\s+de\s+la\s+informaci[oó]n\b"),
    ("infraestructura", r"\binfraestructura\s+it\b|\bdevops\b|\bcloud\b"),
]


def score_and_classify(job: dict, profile: dict, include_egresado: bool = False) -> tuple:
    # No incluir 'query' ni boilerplate genérico para evitar falsos positivos
    title_low = job.get("title", "").lower()
    snippet_low = job.get("description_snippet", "").lower()
    comp_low = job.get("company", "").lower()
    text = f"{title_low} {snippet_low} {comp_low}"

    loc_low = job.get("location", "").lower()
    if any(bad_loc in loc_low for bad_loc in ("estados unidos", "united states", "españa", "spain", "india")):
        return 0, None, "Fuera de Perú / LatAm Remoto"

    # Hard exclusions (Senior / Lead / Architect / +4 years)
    hard_excludes = [
        r"\bsenior\b", r"\bsr\.?\b", r"\blead\b", r"\bprincipal\b",
        r"\barquitecto\b", r"\barchitect\b", r"\bmanager\b", r"\bjefe\b",
        r"\b[4-9]\+?\s*a[ñn]os\b",
    ]
    for pat in hard_excludes:
        if re.search(pat, title_low):
            return 0, None, "Descartada por nivel Senior/Liderazgo"

    # Temporary exclusion: offers requiring Egresado / Bachiller / Titulado / Prácticas Profesionales only
    exclude_grad = bool((profile.get("filtrosDescarte") or {}).get("excluirRequiereEgresadoOBachiller", False))
    if exclude_grad and not include_egresado:
        title_allows_student = bool(
            re.search(
                r"\b(pre[\s/-]?profesional|pre\s+y\s+profesional|estudiante|[uú]ltimos\s+ciclos)\b",
                title_low,
            )
        )
        requires_grad_title = bool(
            re.search(
                r"\b(practicante\s+profesional|pr[aá]cticas\s+profesionales|bachiller|titulado|egresado)\b",
                title_low,
            )
        )
        if requires_grad_title and not title_allows_student:
            return 0, None, "Descartada: exige Egresado/Bachiller obligatorio"

        req_clause_m = re.search(r"se requiere:\s*(.{0,120})", snippet_low)
        req_clause = req_clause_m.group(1) if req_clause_m else snippet_low
        clause_allows_student = any(
            s in req_clause
            for s in ("estudiante", "preprofesional", "pre-profesional", "pre profesional", "en curso", "ciclo")
        )
        requires_grad_snippet = (
            ("egresado" in req_clause and not clause_allows_student)
            or ("vacantes profesional" in snippet_low and "preprofesional" not in snippet_low and "pre y profesional" not in snippet_low)
            or (bool(re.search(r"\b(bachiller|titulado)\b", req_clause)) and not clause_allows_student)
        )
        if requires_grad_snippet and not title_allows_student:
            return 0, None, "Descartada: exige Egresado/Bachiller obligatorio"

    # Excluir inglés avanzado / alto y soporte de hardware / reparación de PCs
    english_excludes = [
        r"\bingl[eé]s\s+(?:avanzado|alto|fluido|nativo|biling[üu]e|c1|c2|b2)\b",
        r"\badvanced\s+english\b",
        r"\benglish\s+(?:advanced|fluent|c1|c2|b2)\b",
        r"\bfluent\s+(?:in\s+)?english\b",
        r"\bbiling[üu]e\b",
        r"\bbilingual\b",
    ]
    for pat in english_excludes:
        if re.search(pat, text):
            return 0, None, "Descartada por exigir inglés avanzado"

    hardware_excludes = [
        r"\bmantenimiento\s+(?:de\s+)?(?:computador|pc|equipo|hardware|impresora)",
        r"\breparaci[oó]n\s+(?:de\s+)?(?:computador|pc|equipo|hardware|laptop)",
        r"\bhardware\b",
        r"\bantivirus\b",
        r"\bformateo\b",
        r"\bensamblaje\b",
        r"\bsoporte\s+t[eé]cnico\b",
        r"\bmesa\s+de\s+ayuda\b",
        r"\bhelp\s*desk\b",
    ]
    for pat in hardware_excludes:
        if re.search(pat, text):
            return 0, None, "Descartada por hardware / mantenimiento de PC"

    # Discard unrelated non-tech internships that sometimes appear in broad listings
    non_tech_title_pats = [
        r"\bcontabilidad\b", r"\bsecretariado\b", r"\bcr[eé]ditos\b", r"\basesor\s+de\s+negocios\b",
        r"\bderecho\b", r"\bpsicolog[ií]a\b", r"\benfermer[ií]a\b", r"\bdise[ñn]o\s+gr[aá]fico\b",
        r"\bssoma\b", r"\bauditor[ií]a\s+interna\b", r"\bauditor[ií]a\b", r"\bcostos\b",
        r"\blandscape\s+salud\b", r"\bprocesos\s+de\s+afiliados\b", r"\bcompras\b",
        r"\bcomercial\b", r"\bventas\b", r"\bmarketing\b", r"\brrhh\b", r"\brecursos\s+humanos\b",
        r"\blog[ií]stica\b", r"\btextil\b", r"\bproducci[oó]n\b",
    ]
    strong_tech_in_title = bool(
        re.search(
            r"\b(software|sistemas?|ti|inform[aá]tic[ao]|datos|qa|testing|program\w*|desarroll\w*|java|python|ia|ciberseguridad|infraestructura|backend|fullstack)\b",
            title_low,
        )
    )
    if any(re.search(p, title_low) for p in non_tech_title_pats) and not strong_tech_in_title:
        return 0, None, "Fuera de área TI/Software"

    java_hits = _word_hits(JAVA_BACKEND_PATTERNS, text)
    qa_hits = _word_hits(QA_TESTING_PATTERNS, text)
    soft_hits = _word_hits(SOFTWARE_GENERAL_PATTERNS, text)
    all_tech = sorted(set(java_hits + qa_hits + soft_hits))

    if not all_tech:
        return 0, None, "Sin coincidencia técnica TI/Software"

    score = 35
    matched_tags = []

    if re.search(r"\b(practicante|pr[aá]cticas|becario|intern|trainee)\b", title_low):
        score += 25
        matched_tags.append("Nivel Prácticas/Trainee")
    elif re.search(r"\b(junior|jr\.?|asistente|auxiliar|formaci[oó]n)\b", title_low):
        score += 18
        matched_tags.append("Nivel Junior/Asistente")

    is_public = any(pk in text for pk in PUBLIC_SECTOR_HINTS)
    if is_public:
        score += 5
        if re.search(r"\bpre[\s-]?profesional\b", text):
            matched_tags.append("Sector Público (Estudios)")
        else:
            matched_tags.append("Sector Público")

    # Puntos por coincidencias técnicas reales (máx +32) + bono si está en el título
    score += min(32, len(all_tech) * 8)
    title_core_tech = bool(
        re.search(
            r"\b(java|spring|backend|back[\s-]?end|qa|testing|tester|playwright|software|desarroll\w*|python|fullstack|full[\s-]?stack|ia|inteligencia\s+artificial)\b",
            title_low,
        )
    )
    if title_core_tech:
        score += 8

    matched_tags.extend(all_tech[:5])

    # Clasificación precisa de CV
    qa_in_title = bool(re.search(r"\b(qa|testing|tester|calidad|pruebas)\b", title_low))
    java_in_title = bool(re.search(r"\b(java|spring|backend|back[\s-]?end|microservicios?)\b", title_low))
    dev_in_title = bool(re.search(r"\b(desarroll\w*|software|program\w*|integraci[oó]n)\b", title_low))
    ai_or_full_in_title = bool(re.search(r"\b(ia|inteligencia\s+artificial|bots?|rpa|full[\s-]?stack|python|datos|business\s+intelligence)\b", title_low))

    if qa_in_title or (qa_hits and len(qa_hits) >= len(java_hits) and not ai_or_full_in_title):
        cv_key = "qa_testing"
    elif java_in_title or (java_hits and not ai_or_full_in_title) or (dev_in_title and not ai_or_full_in_title):
        cv_key = "java_backend"
    else:
        cv_key = "software_freelance"

    # Páginas índice multi-vacante (ej. ConvocatoriasDeTrabajo -> practicas.pe/convocatoria-*)
    is_index_page = "practicas.pe/convocatoria-" in job.get("url", "").lower()
    if is_index_page:
        score = min(score, 72)
        matched_tags.append("Listado multi-vacante")

    return min(99, score), cv_key, ", ".join(matched_tags) if matched_tags else "Ingeniería de Software"


def render_html_dashboard(report: dict, min_score: int = 55, tracker: dict | None = None) -> str:
    vacancies = report.get("vacancies") or []
    gen_at = pyhtml.escape(str(report.get("generatedAt") or ""))
    raw_count = int(report.get("totalRawFetched") or len(vacancies))
    qual_count = len(vacancies)
    tracker_apps = (tracker or {}).get("applications") or []
    tracker_apps_json = json.dumps(tracker_apps, ensure_ascii=False).replace("</", "<\\/")

    cv_labels = {
        "java_backend": ("Java / Spring Boot", "badge-java"),
        "qa_testing": ("QA / Testing", "badge-qa"),
        "software_freelance": ("Software / Freelance", "badge-soft"),
    }

    rows_html = []
    for v in vacancies:
        vid = int(v.get("id") or 0)
        score = int(v.get("matchScore") or 0)
        score_cls = "score-high" if score >= 85 else ("score-mid" if score >= 70 else "score-base")
        cv_key = str(v.get("recommendedCv") or "java_backend")
        cv_label, cv_cls = cv_labels.get(cv_key, (cv_key, "badge-soft"))
        title = pyhtml.escape(str(v.get("title") or ""))
        comp = pyhtml.escape(str(v.get("company") or ""))
        loc = pyhtml.escape(str(v.get("location") or ""))
        src = pyhtml.escape(str(v.get("source") or ""))
        signals = pyhtml.escape(str(v.get("matchSignals") or ""))
        date_s = pyhtml.escape(str(v.get("date") or "Reciente"))
        url = pyhtml.escape(str(v.get("url") or "#"), quote=True)
        search_blob = pyhtml.escape(f"{title} {comp} {loc} {signals} {cv_key}".lower(), quote=True)

        rows_html.append(f"""      <tr data-id="{vid}" data-cv="{pyhtml.escape(cv_key, quote=True)}" data-url="{url}" data-title="{title}" data-company="{comp}" data-location="{loc}" data-search="{search_blob}">
        <th scope="row">
          <label class="pick-wrap">
            <input type="checkbox" class="job-pick" value="{vid}" aria-label="Seleccionar vacante {vid}: {title}">
            <span class="id-pill">#{vid:02d}</span>
            <span class="job-title-text">{title}</span>
          </label>
          <div class="signals-sub">{signals} · {src} ({date_s})</div>
        </th>
        <td><span class="score-pill {score_cls}">{score}%</span></td>
        <td class="cell-company">{comp}</td>
        <td>{loc}</td>
        <td><span class="cv-badge {cv_cls}">{cv_label}</span></td>
        <td class="actions-cell">
          <a class="btn-link" href="{url}" target="_blank" rel="noopener noreferrer">Abrir oferta ↗</a>
          <button type="button" class="btn-ghost" data-cmd="python scripts/tailor_cv.py --from-vacancy-id {vid}">Comando CV</button>
          <button type="button" class="btn-applied" data-apply-id="{vid}">✓ Ya postulé</button>
        </td>
      </tr>""")

    rows_joined = "\n".join(rows_html) if rows_html else (
        '<tr><th scope="row" colspan="6">No se encontraron vacantes nuevas con ese puntaje mínimo.</th></tr>'
    )

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Tablero de Vacantes ({gen_at}) — Orquestador</title>
  <style>
    :root {{
      color-scheme: dark;
      --bg: #0b101b;
      --panel: #131b2e;
      --panel-hover: #19243d;
      --border: #263452;
      --text: #f1f5f9;
      --muted: #94a3b8;
      --accent: #38bdf8;
      --green: #22c55e;
      --amber: #facc15;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 24px clamp(14px, 3vw, 40px);
      font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.45;
    }}
    header {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: flex-end;
      gap: 16px;
      margin-block-end: 20px;
    }}
    h1 {{ margin: 0; font-size: 1.5rem; letter-spacing: -0.02em; }}
    .meta {{ color: var(--muted); font-size: 0.9rem; margin-block-start: 4px; }}
    .kpis {{ display: flex; gap: 12px; flex-wrap: wrap; }}
    .kpi {{
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 10px 16px;
      min-inline-size: 135px;
    }}
    .kpi strong {{ display: block; font-size: 1.25rem; color: var(--accent); }}
    .kpi span {{ font-size: 0.78rem; color: var(--muted); }}
    .toolbar {{
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      align-items: center;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 12px 14px;
      margin-block-end: 16px;
    }}
    .search-input {{
      flex: 1 1 240px;
      background: #090e18;
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 9px;
      padding: 9px 12px;
      font-size: 0.92rem;
    }}
    .filter-btn, .btn-ghost, .btn-primary {{
      cursor: pointer;
      border-radius: 9px;
      font-size: 0.84rem;
      font-weight: 600;
      padding: 8px 12px;
      border: 1px solid var(--border);
      background: #0f1626;
      color: var(--text);
      transition: background 0.15s, border-color 0.15s;
    }}
    .filter-btn[aria-pressed="true"] {{
      background: #13314d;
      border-color: var(--accent);
      color: #e0f2fe;
    }}
    .btn-primary {{
      background: #0284c7;
      border-color: #38bdf8;
      color: #ffffff;
    }}
    .batch-bar {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      background: #10243a;
      border: 1px solid #1d4ed8;
      border-radius: 12px;
      padding: 10px 16px;
      margin-block-end: 16px;
    }}
    .batch-bar code {{
      color: #bae6fd;
      font-size: 0.86rem;
      word-break: break-all;
    }}
    .table-wrapper {{
      overflow: auto;
      max-inline-size: 100%;
      max-block-size: min(720px, 76vh);
      container-type: inline-size;
      border: 1px solid var(--border);
      border-radius: 14px;
      background: var(--panel);
    }}
    table {{
      inline-size: 100%;
      border-collapse: separate;
      border-spacing: 0;
      --label-2: "Match";
      --label-3: "Empresa";
      --label-4: "Ubicación";
      --label-5: "CV Sugerido";
      --label-6: "Acciones";
    }}
    caption {{
      position: absolute;
      inline-size: 1px;
      block-size: 1px;
      overflow: hidden;
      clip-path: inset(50%);
      white-space: nowrap;
    }}
    thead {{
      position: sticky;
      inset-block-start: 0;
      z-index: 3;
    }}
    thead th {{
      background: #0e1525;
      color: var(--muted);
      font-size: 0.78rem;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      text-align: start;
      padding: 12px 14px;
      border-block-end: 1px solid var(--border);
      white-space: nowrap;
    }}
    tbody th, tbody td {{
      padding: 12px 14px;
      border-block-end: 1px solid var(--border);
      vertical-align: middle;
      font-size: 0.9rem;
    }}
    tbody th {{
      position: sticky;
      inset-inline-start: 0;
      z-index: 1;
      background: var(--panel);
      text-align: start;
      font-weight: 600;
      min-inline-size: 290px;
    }}
    tbody tr:hover th, tbody tr:hover td {{ background: var(--panel-hover); }}
    tbody tr.is-picked th, tbody tr.is-picked td {{ background: #11263c; }}
    .pick-wrap {{ display: flex; align-items: center; gap: 8px; cursor: pointer; }}
    .job-pick {{ inline-size: 17px; block-size: 17px; accent-color: var(--accent); cursor: pointer; }}
    .id-pill {{
      font-family: Consolas, monospace;
      font-size: 0.78rem;
      color: var(--accent);
      background: #091322;
      padding: 2px 6px;
      border-radius: 6px;
      border: 1px solid #1e3a5f;
    }}
    .signals-sub {{ color: var(--muted); font-size: 0.76rem; font-weight: 400; margin-block-start: 4px; padding-inline-start: 26px; }}
    .score-pill {{
      display: inline-block;
      padding: 3px 9px;
      border-radius: 999px;
      font-weight: 700;
      font-size: 0.82rem;
    }}
    .score-high {{ background: #052e16; color: #4ade80; border: 1px solid #166534; }}
    .score-mid {{ background: #3b2f06; color: var(--amber); border: 1px solid #854d0e; }}
    .score-base {{ background: #1e293b; color: #cbd5e1; border: 1px solid #475569; }}
    .cv-badge {{
      display: inline-block;
      padding: 4px 10px;
      border-radius: 8px;
      font-size: 0.78rem;
      font-weight: 600;
      white-space: nowrap;
    }}
    .badge-java {{ background: #1e1b4b; color: #a5b4fc; border: 1px solid #3730a3; }}
    .badge-qa {{ background: #042f2e; color: #5eead4; border: 1px solid #115e59; }}
    .badge-soft {{ background: #2e1065; color: #d8b4fe; border: 1px solid #6b21a8; }}
    .actions-cell {{ white-space: nowrap; display: flex; gap: 8px; align-items: center; }}
    .btn-link {{
      display: inline-block;
      text-decoration: none;
      background: #1d4ed8;
      color: #ffffff;
      padding: 7px 12px;
      border-radius: 8px;
      font-size: 0.82rem;
      font-weight: 600;
    }}
    .btn-link:hover {{ background: #2563eb; }}
    .btn-applied {{
      cursor: pointer;
      border-radius: 8px;
      font-size: 0.82rem;
      font-weight: 600;
      padding: 7px 11px;
      border: 1px solid #166534;
      background: #052e16;
      color: #4ade80;
    }}
    .btn-applied:hover {{ background: #14532d; }}
    .applied-panel {{
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 16px;
    }}
    .applied-header {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      margin-block-end: 12px;
    }}
    .applied-header h2 {{ margin: 0; font-size: 1.1rem; }}
    .status-pill {{
      display: inline-block;
      padding: 3px 9px;
      border-radius: 999px;
      font-size: 0.78rem;
      font-weight: 600;
      background: #052e16;
      color: #4ade80;
      border: 1px solid #166534;
    }}
    @container (width < 760px) {{
      table, thead, tbody, tr, th, td {{ display: block; }}
      thead {{ display: none; }}
      tr {{ margin-block-end: 12px; border: 1px solid var(--border); border-radius: 10px; overflow: hidden; }}
      tbody th {{ position: sticky; inset-block-start: 0; z-index: 2; min-inline-size: 0; background: #162038; }}
      td:nth-child(2)::before {{ content: var(--label-2) ": "; color: var(--muted); font-weight: 600; }}
      td:nth-child(3)::before {{ content: var(--label-3) ": "; color: var(--muted); font-weight: 600; }}
      td:nth-child(4)::before {{ content: var(--label-4) ": "; color: var(--muted); font-weight: 600; }}
      td:nth-child(5)::before {{ content: var(--label-5) ": "; color: var(--muted); font-weight: 600; }}
      td:nth-child(6)::before {{ content: var(--label-6) ": "; color: var(--muted); font-weight: 600; }}
    }}
  </style>
</head>
<body>
  <header>
    <div>
      <h1> Radar de Vacantes </h1>
      <div class="meta">Actualizado: {gen_at} · Filtro mínimo: &ge;{min_score}% · Cero tokens de navegador</div>
    </div>
    <div class="kpis">
      <div class="kpi"><strong>{raw_count}</strong><span>Escaneadas HTTP</span></div>
      <div class="kpi"><strong id="visible-count">{qual_count}</strong><span>Visibles / Aptas</span></div>
      <div class="kpi"><strong id="picked-count">0</strong><span>Elegidas para postular</span></div>
      <div class="kpi"><strong id="applied-count">0</strong><span>Postulados</span></div>
    </div>
  </header>

  <div class="toolbar" role="search">
    <input id="q" class="search-input" type="search" placeholder="Filtrar por puesto, empresa, distrito, Java, SQL, QA...">
    <button type="button" class="filter-btn" data-filter="all" aria-pressed="true">Todas</button>
    <button type="button" class="filter-btn" data-filter="java_backend" aria-pressed="false">Java / Backend</button>
    <button type="button" class="filter-btn" data-filter="qa_testing" aria-pressed="false">QA / Testing</button>
    <button type="button" class="filter-btn" data-filter="software_freelance" aria-pressed="false">Software / Freelance</button>
    <button type="button" class="filter-btn" data-filter="picked" aria-pressed="false"> Elegidas</button>
    <button type="button" class="filter-btn" data-filter="applied" aria-pressed="false">✅ Postulados</button>
  </div>

  <div class="batch-bar" id="batch-bar">
    <div>
      <strong>Postulación por Lote (`Flash`):</strong>
      <code id="batch-prompt">Marca con ✓ las vacantes que te interesen para generar tu orden lista.</code>
    </div>
    <button type="button" id="copy-batch" class="btn-primary">Copiar orden de lote</button>
  </div>

  <div tabindex="0" role="region" aria-labelledby="vacancies-caption" class="table-wrapper" id="main-table-wrap">
    <table>
      <caption id="vacancies-caption">Vacantes filtradas para prácticas y puestos junior de Ingeniería de Software</caption>
      <thead>
        <tr>
          <th scope="col">ID / Puesto y Señales</th>
          <th scope="col">Match</th>
          <th scope="col">Empresa</th>
          <th scope="col">Ubicación</th>
          <th scope="col">CV Sugerido</th>
          <th scope="col">Acciones</th>
        </tr>
      </thead>
      <tbody id="jobs-body">
{rows_joined}
      </tbody>
    </table>
  </div>

  <section id="applied-section" class="applied-panel" hidden>
    <div class="applied-header">
      <div>
        <h2> Puestos Postulados</h2>
        <div class="meta">Incluye tus postulaciones registradas en <code>postulaciones_tracker.json</code> y las que marques aquí como <strong>Ya postulé</strong>.</div>
      </div>
      <button type="button" id="copy-applied-json" class="btn-ghost">Copiar JSON para tracker</button>
    </div>
    <div tabindex="0" class="table-wrapper">
      <table>
        <thead>
          <tr>
            <th scope="col">Puesto</th>
            <th scope="col">Fecha</th>
            <th scope="col">Empresa</th>
            <th scope="col">Ubicación</th>
            <th scope="col">Estado</th>
            <th scope="col">Acciones</th>
          </tr>
        </thead>
        <tbody id="applied-body"></tbody>
      </table>
    </div>
  </section>

  <script>
    const STORAGE_KEY = "orquestador_picked_jobs_v1";
    const APPLIED_KEY = "orquestador_applied_jobs_v1";
    const TRACKER_APPS = {tracker_apps_json};
    const saved = new Set(JSON.parse(localStorage.getItem(STORAGE_KEY) || "[]"));
    const appliedMap = new Map(Object.entries(JSON.parse(localStorage.getItem(APPLIED_KEY) || "{{}}")));
    let activeFilter = "all";

    const rows = Array.from(document.querySelectorAll("#jobs-body tr[data-id]"));
    const searchInput = document.getElementById("q");
    const visibleCountEl = document.getElementById("visible-count");
    const pickedCountEl = document.getElementById("picked-count");
    const appliedCountEl = document.getElementById("applied-count");
    const batchPromptEl = document.getElementById("batch-prompt");
    const batchBarEl = document.getElementById("batch-bar");
    const mainTableWrap = document.getElementById("main-table-wrap");
    const appliedSection = document.getElementById("applied-section");
    const appliedBody = document.getElementById("applied-body");

    function escHtml(str) {{
      return String(str || "").replace(/[&<>"']/g, (ch) => ({{
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
      }}[ch]));
    }}

    function getAllApplied() {{
      const merged = new Map();
      for (const a of TRACKER_APPS) {{
        if (!a || !a.url) continue;
        merged.set(a.url, {{
          url: a.url,
          title: a.title || "",
          company: a.company || "",
          location: a.location || "Lima, Perú",
          date: a.date || "",
          status: a.status || "Registrada en tracker",
          fromTracker: true,
        }});
      }}
      for (const [url, item] of appliedMap.entries()) {{
        merged.set(url, {{ ...item, url, fromTracker: false }});
      }}
      return Array.from(merged.values());
    }}

    function renderAppliedTable(term) {{
      const items = getAllApplied();
      appliedCountEl.textContent = String(items.length);
      const filtered = items.filter((it) => {{
        if (!term) return true;
        return `${{it.title}} ${{it.company}} ${{it.location}} ${{it.status}}`.toLowerCase().includes(term);
      }});
      if (!filtered.length) {{
        appliedBody.innerHTML = '<tr><th scope="row" colspan="6">Aún no hay postulaciones registradas en esta vista.</th></tr>';
        return 0;
      }}
      appliedBody.innerHTML = filtered.map((it) => `
        <tr>
          <th scope="row"><span class="job-title-text">${{escHtml(it.title)}}</span></th>
          <td>${{escHtml(it.date || "Hoy")}}</td>
          <td class="cell-company">${{escHtml(it.company)}}</td>
          <td>${{escHtml(it.location || "Lima, Perú")}}</td>
          <td><span class="status-pill">${{escHtml(it.status || "Postulado")}}</span></td>
          <td class="actions-cell">
            <a class="btn-link" href="${{escHtml(it.url)}}" target="_blank" rel="noopener noreferrer">Abrir oferta ↗</a>
            ${{it.fromTracker ? "" : `<button type="button" class="btn-ghost" data-unapply-url="${{escHtml(it.url)}}">Quitar</button>`}}
          </td>
        </tr>
      `).join("");
      return filtered.length;
    }}

    function syncUI() {{
      const term = searchInput.value.trim().toLowerCase();
      const showingApplied = activeFilter === "applied";
      mainTableWrap.hidden = showingApplied;
      batchBarEl.hidden = showingApplied;
      appliedSection.hidden = !showingApplied;

      const appliedUrls = new Set(getAllApplied().map((x) => x.url));
      const appliedVis = renderAppliedTable(term);

      let vis = 0;
      const pickedIds = [];

      for (const row of rows) {{
        const id = Number(row.dataset.id);
        const url = row.dataset.url || "";
        const isApplied = appliedUrls.has(url);
        const cb = row.querySelector(".job-pick");
        const isPicked = !isApplied && saved.has(id);
        if (cb) cb.checked = isPicked;
        row.classList.toggle("is-picked", isPicked);
        if (isPicked) pickedIds.push(id);

        const matchCv = activeFilter === "all"
          || (activeFilter === "picked" ? isPicked : row.dataset.cv === activeFilter);
        const matchText = !term || (row.dataset.search || "").includes(term);
        const show = !showingApplied && !isApplied && matchCv && matchText;
        row.hidden = !show;
        if (show) vis++;
      }}

      visibleCountEl.textContent = String(showingApplied ? appliedVis : vis);
      pickedCountEl.textContent = String(pickedIds.length);
      batchPromptEl.textContent = pickedIds.length
        ? `Postula en lote (Model flash) a los IDs [${{pickedIds.join(", ")}}] de vacantes_hoy.json generando primero sus CVs con tailor_cv.py`
        : "Marca con ✓ las vacantes que te interesen para generar tu orden lista.";
      localStorage.setItem(STORAGE_KEY, JSON.stringify(pickedIds));
      localStorage.setItem(APPLIED_KEY, JSON.stringify(Object.fromEntries(appliedMap)));
    }}

    document.getElementById("jobs-body").addEventListener("change", (e) => {{
      if (!e.target.classList.contains("job-pick")) return;
      const id = Number(e.target.value);
      if (e.target.checked) saved.add(id);
      else saved.delete(id);
      syncUI();
    }});

    document.getElementById("jobs-body").addEventListener("click", async (e) => {{
      const applyBtn = e.target.closest("button[data-apply-id]");
      if (applyBtn) {{
        const row = applyBtn.closest("tr[data-id]");
        if (!row) return;
        const url = row.dataset.url || "";
        const id = Number(row.dataset.id);
        if (url) {{
          appliedMap.set(url, {{
            date: new Date().toISOString().slice(0, 10),
            company: row.dataset.company || "",
            title: row.dataset.title || "",
            location: row.dataset.location || "",
            url,
            cv: row.dataset.cv || "",
            status: "Postulado (marcado en tablero)",
          }});
          saved.delete(id);
          syncUI();
        }}
        return;
      }}

      const btn = e.target.closest("button[data-cmd]");
      if (!btn) return;
      await navigator.clipboard.writeText(btn.dataset.cmd);
      const prev = btn.textContent;
      btn.textContent = "¡Copiado!";
      setTimeout(() => {{ btn.textContent = prev; }}, 1200);
    }});

    appliedBody.addEventListener("click", (e) => {{
      const unapplyBtn = e.target.closest("button[data-unapply-url]");
      if (!unapplyBtn) return;
      appliedMap.delete(unapplyBtn.dataset.unapplyUrl);
      syncUI();
    }});

    document.getElementById("copy-applied-json").addEventListener("click", async (e) => {{
      const items = Array.from(appliedMap.values());
      await navigator.clipboard.writeText(JSON.stringify(items, null, 2));
      const btn = e.currentTarget;
      const prev = btn.textContent;
      btn.textContent = "¡JSON copiado!";
      setTimeout(() => {{ btn.textContent = prev; }}, 1400);
    }});

    for (const btn of document.querySelectorAll(".filter-btn")) {{
      btn.addEventListener("click", () => {{
        activeFilter = btn.dataset.filter;
        for (const b of document.querySelectorAll(".filter-btn")) {{
          b.setAttribute("aria-pressed", String(b === btn));
        }}
        syncUI();
      }});
    }}

    searchInput.addEventListener("input", syncUI);

    document.getElementById("copy-batch").addEventListener("click", async (e) => {{
      await navigator.clipboard.writeText(batchPromptEl.textContent);
      const btn = e.currentTarget;
      const prev = btn.textContent;
      btn.textContent = "¡Orden copiada!";
      setTimeout(() => {{ btn.textContent = prev; }}, 1400);
    }});

    syncUI();
  </script>
</body>
</html>
"""


def main() -> None:
    parser = argparse.ArgumentParser(description="Escáner 0-Tokens de vacantes acordes a tu perfil.")
    parser.add_argument("--queries", nargs="+", default=DEFAULT_QUERIES, help="Consultas a buscar")
    parser.add_argument("--days", type=int, default=7, help="Antigüedad máxima en días (defecto: 7)")
    parser.add_argument("--min-score", type=int, default=55, help="Puntaje mínimo de ajuste (0-100)")
    parser.add_argument("--include-egresado", action="store_true", help="Incluye vacantes que exigen constancia de egresado o bachiller")
    parser.add_argument("--html-only", action="store_true", help="Regenera vacantes_hoy.html al instante desde vacantes_hoy.json sin usar red")
    args = parser.parse_args()

    tracker = json.loads(TRACKER_PATH.read_text(encoding="utf-8")) if TRACKER_PATH.exists() else {}

    if args.html_only and OUT_JSON.exists():
        report = json.loads(OUT_JSON.read_text(encoding="utf-8"))
        OUT_HTML.write_text(render_html_dashboard(report, min_score=args.min_score, tracker=tracker), encoding="utf-8")
        print(f"[OK] Tablero HTML regenerado al instante: {OUT_HTML}")
        return

    profile = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    seen_urls = set(normalize_url(u) for u in tracker.get("evaluatedUrls", []))
    seen_urls.update(normalize_url(a.get("url", "")) for a in tracker.get("applications", []))

    raw_jobs = []
    t0 = time.perf_counter()
    print(f"[Radar 0-Tokens] Escaneando {len(args.queries)} búsquedas en paralelo (últimos {args.days} días) + portales locales/Estado...")

    def _run_linkedin_batch() -> list:
        batch = []
        for q in args.queries:
            batch.extend(fetch_linkedin_guest(q, location="Peru", days=args.days))
            time.sleep(0.35)
        return batch

    tasks = [
        _run_linkedin_batch,
        fetch_practicas_pe,
        fetch_convocatorias_trabajo,
        fetch_computrabajo,
    ] + [lambda q=q: fetch_getonboard(q) for q in args.queries]

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(fn) for fn in tasks]
        for fut in as_completed(futures):
            try:
                raw_jobs.extend(fut.result() or [])
            except Exception as exc:
                print(f"  [Aviso hilo escaneo]: {exc}")

    elapsed = round(time.perf_counter() - t0, 1)
    print(f"[Radar 0-Tokens] Escaneo paralelo completado en {elapsed}s ({len(raw_jobs)} ofertas brutas).")

    dedup = {}
    for j in raw_jobs:
        u = j.get("url")
        if not u or u in seen_urls or u in dedup:
            continue
        score, cv_key, reason = score_and_classify(j, profile, include_egresado=args.include_egresado)
        if score >= args.min_score and cv_key:
            j["matchScore"] = score
            j["recommendedCv"] = cv_key
            j["matchSignals"] = reason
            dedup[u] = j

    ranked = sorted(dedup.values(), key=lambda x: (x["matchScore"], x.get("date", "")), reverse=True)
    for idx, item in enumerate(ranked, start=1):
        item["id"] = idx

    report = {
        "generatedAt": datetime.datetime.now().isoformat(timespec="seconds"),
        "totalRawFetched": len(raw_jobs),
        "totalQualified": len(ranked),
        "vacancies": ranked,
    }
    OUT_JSON.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    md_lines = [
        f"# Vacantes Filtradas ({report['generatedAt']})",
        f"- **Analizadas por HTTP ligero (`0 tokens`):** `{len(raw_jobs)}` | **Aptas para tu nivel (`>={args.min_score}%`):** `{len(ranked)}`",
        "",
        "| ID | Match | Puesto | Empresa | Ubicación | CV Sugerido | Enlace |",
        "| :-: | :-: | :--- | :--- | :--- | :--- | :--- |",
    ]
    for v in ranked[:30]:
        md_lines.append(
            f"| `{v['id']}` | **{v['matchScore']}%** | {v['title']} | {v['company']} | "
            f"{v['location']} | `{v['recommendedCv']}` | [Ver oferta]({v['url']}) |"
        )
    OUT_MD.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    OUT_HTML.write_text(render_html_dashboard(report, min_score=args.min_score, tracker=tracker), encoding="utf-8")

    print(f"[OK] {len(ranked)} vacantes aptas guardadas en:\n  - {OUT_HTML}\n  - {OUT_JSON}\n  - {OUT_MD}")
    for v in ranked[:8]:
        print(f"  #{v['id']:02d} [{v['matchScore']}% | {v['recommendedCv']}] {v['title']} — {v['company']} ({v['location']})")


if __name__ == "__main__":
    main()
