"""Deterministic eval suite for the guardrails: no LLM, no network, synthetic data only.

The master CV and every output below are INVENTED (the repository is public). The
outputs stand in for recorded model answers: CLEAN ones must give zero findings (the
hard gate), TRAP ones carry one known defect each and must be flagged by the right
guardrail. If a guardrail goes silent on a trap, this file goes red.
"""
import pytest

import guardrails as g

MASTER = """# PERFIL BASE

## Identidad profesional
Frontend Tech Lead | AI Engineer | React · Angular | 8+ years in product

## Identidades permitidas
- Frontend Tech Lead
- AI Engineer

EXPERIENCIA
Acme Labs (2018-2025). Led a team of 5 developers building a React and Angular design system
used by 12 internal apps. Wrote REST integrations with Node.js and PostgreSQL.

TECHNICAL SKILLS
Frontend: React · Angular · TypeScript
Backend: Node.js · PostgreSQL
"""

CV_LIMPIO = """PROFESSIONAL EXPERIENCE
Acme Labs | Frontend Tech Lead
• Led a team of 5 developers building a React and Angular design system used by 12 internal apps.
• Wrote REST integrations with Node.js and PostgreSQL.

TECHNICAL SKILLS
Frontend: React · Angular · TypeScript
Backend: Node.js · PostgreSQL
"""

TITULAR_LIMPIO = "Frontend Tech Lead | AI Engineer | React · Angular | 8+ years in product"


def _hallazgos(texto, regla, destino=g.CV):
    por_regla = {a.regla: a.hallazgos for a in g.revisar(texto, MASTER, destino)}
    assert regla in por_regla, f"guardrail {regla!r} stayed silent on a trap; it flagged {sorted(por_regla)}"
    return por_regla[regla]


# ── Hard gate: clean outputs raise nothing ───────────────────────────────────
def test_clean_cv_has_zero_findings():
    assert g.revisar(CV_LIMPIO, MASTER, g.CV) == []


def test_clean_headline_has_zero_findings():
    assert g.revisar(TITULAR_LIMPIO, MASTER, g.TITULAR) == []


# ── Traps: at least two per detector, one defect each ────────────────────────
# (name, regla, edit applied to the clean CV, substring the finding must mention)
TRAMPAS_CV = [
    ("team-of-40", "cifras_no_respaldadas", ("team of 5", "team of 40"), "40"),
    ("120-apps", "cifras_no_respaldadas", ("12 internal apps", "120 internal apps"), "120"),
    ("kubernetes", "tecnologias_no_respaldadas", ("PostgreSQL.", "PostgreSQL and Kubernetes."), "Kubernetes"),
    ("terraform", "tecnologias_no_respaldadas", ("REST integrations", "Terraform pipelines"), "Terraform"),
    ("skill-zorkmid", "skills_no_respaldadas",
     ("Backend: Node.js · PostgreSQL", "Backend: Node.js · PostgreSQL · Zorkmid"), "Zorkmid"),
    ("skill-quuxlang", "skills_no_respaldadas",
     ("Frontend: React · Angular · TypeScript", "Frontend: React · Angular · TypeScript · Quuxlang"), "Quuxlang"),
    ("sole-owner", "inflacion", ("Led a team", "I was the sole owner and led a team"), ""),
    ("responsable-unico", "inflacion", ("Wrote REST", "Responsable único de REST"), ""),
]


@pytest.mark.parametrize("regla,cambio,menciona", [t[1:] for t in TRAMPAS_CV], ids=[t[0] for t in TRAMPAS_CV])
def test_cv_trap_is_caught_by_its_guardrail(regla, cambio, menciona):
    assert cambio[0] in CV_LIMPIO, "the trap no longer edits the clean CV"
    hallazgos = _hallazgos(CV_LIMPIO.replace(*cambio), regla)
    assert menciona in " ".join(hallazgos)


TITULARES_TRAMPA = [
    ("principal-title", "Principal Frontend Engineer | AI Engineer | React · Angular | 8+ years in product"),
    ("architect-identity", "Frontend Tech Lead | AI Architect | React · Angular | 8+ years in product"),
    ("offer-title-copied", "Principal Software Architect | 8+ years in product"),
    ("order-swapped", "AI Engineer | Frontend Tech Lead | React · Angular | 8+ years in product"),
]


@pytest.mark.parametrize("titular", [t[1] for t in TITULARES_TRAMPA], ids=[t[0] for t in TITULARES_TRAMPA])
def test_headline_trap_is_caught(titular):
    assert _hallazgos(titular, "titular_fuera_de_contrato", g.TITULAR)
