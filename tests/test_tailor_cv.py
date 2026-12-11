import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import tailor_cv  # noqa: E402


def test_slugify():
    assert tailor_cv.slugify("Empresa XYZ S.A.C.") == "Empresa_XYZ_S_A_C"
    assert tailor_cv.slugify("   ") == "General"


def test_inject_customizations():
    sample_html = (ROOT / "perfil_candidato" / "cv" / "cv_ejemplo.html").read_text(encoding="utf-8")
    out = tailor_cv.inject_customizations(
        sample_html,
        headline="Analista Administrativo Junior",
        summary="Resumen adaptado para prueba.",
        keywords="Excel, SAP, Power BI",
    )
    assert '<div class="headline">Analista Administrativo Junior</div>' in out
    assert "Resumen adaptado para prueba." in out
    assert "Enfoque y Competencias ATS:" in out
    assert "Excel, SAP, Power BI" in out


def test_web_home():
    from fastapi.testclient import TestClient
    import app

    client = TestClient(app.app)
    res_home = client.get("/")
    assert res_home.status_code == 200
    res_perfil = client.get("/perfil")
    assert res_perfil.status_code == 200
    assert "Configuración de Perfil y Filtros" in res_perfil.text
