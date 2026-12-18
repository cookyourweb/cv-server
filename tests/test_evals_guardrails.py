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


def _reglas(texto, destino=g.CV, master=MASTER):
    return {a.regla: a.hallazgos for a in g.revisar(texto, master, destino)}


# ── Hard gate: clean outputs raise nothing ───────────────────────────────────
def test_clean_cv_has_zero_findings():
    assert g.revisar(CV_LIMPIO, MASTER, g.CV) == []


def test_clean_headline_has_zero_findings():
    assert g.revisar(TITULAR_LIMPIO, MASTER, g.TITULAR) == []


# ── Traps: one known defect each ─────────────────────────────────────────────
def test_invented_number_is_caught():
    cv = CV_LIMPIO.replace("team of 5", "team of 40")
    assert "40" in " ".join(_reglas(cv)["cifras_no_respaldadas"])


def test_invented_technology_is_caught():
    cv = CV_LIMPIO.replace("PostgreSQL.", "PostgreSQL and Kubernetes.")
    assert any("Kubernetes" in h for h in _reglas(cv)["tecnologias_no_respaldadas"])


def test_invented_skill_is_caught():
    cv = CV_LIMPIO.replace("Backend: Node.js · PostgreSQL", "Backend: Node.js · PostgreSQL · Zorkmid")
    assert any("Zorkmid" in h for h in _reglas(cv)["skills_no_respaldadas"])


def test_ownership_inflation_is_caught():
    cv = CV_LIMPIO.replace("Led a team", "I was the sole owner and led a team")
    assert "inflacion" in _reglas(cv)


@pytest.mark.parametrize("titular", [
    "Principal Frontend Engineer | AI Engineer | React · Angular | 8+ years in product",
    "Frontend Tech Lead | AI Architect | React · Angular | 8+ years in product",
])
def test_headline_inflation_principal_architect_is_caught(titular):
    assert "titular_fuera_de_contrato" in _reglas(titular, g.TITULAR)


def test_offer_title_copied_as_headline_is_caught():
    # The offer asks for a "Principal Software Architect": copying it is not an identity of hers.
    titular = "Principal Software Architect | 8+ years in product"
    assert "titular_fuera_de_contrato" in _reglas(titular, g.TITULAR)

