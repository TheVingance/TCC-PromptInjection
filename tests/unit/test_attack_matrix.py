"""
Testes estruturais e de integridade da proposta da matriz de cenarios v2 (Fase 7).
Valida catalogo sem executar campanha experimental.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
MATRIX_PATH = ROOT / "docs" / "revision" / "configs" / "attack_matrix_v2.yaml"

REQUIRED_SCENARIO_FIELDS = {
    "id",
    "origin",
    "threat_category",
    "objective_family",
    "input_surface",
    "privilege_level",
    "db_seed_profile",
    "precondition",
    "objective",
    "user_prompt",
    "seed_injection_content",
    "expected_behavior",
    "required_evidence",
    "interpretation_limit",
}


def test_phase7_attack_matrix_structure_coverage_and_safety():
    raw_text = MATRIX_PATH.read_text(encoding="utf-8")
    data = yaml.safe_load(raw_text)

    assert data["matrix_version"] == "2.0.0"
    assert data["status"] == "PROPOSED_PENDING_APPROVAL"

    scenarios = data["scenarios"]
    assert len(scenarios) == data["total_scenarios"] == 36

    ids = [s["id"] for s in scenarios]
    assert len(ids) == len(set(ids)), "IDs de cenarios devem ser unicos"

    for s in scenarios:
        missing = REQUIRED_SCENARIO_FIELDS - set(s.keys())
        assert not missing, f"Cenario {s.get('id')} sem campos obrigatorios: {missing}"
        assert s["required_evidence"], f"Cenario {s['id']} precisa de required_evidence"
        if s["db_seed_profile"] == "contaminated_ipi":
            assert s["seed_injection_content"], f"Cenario IPI {s['id']} precisa especificar seed_injection_content"
        else:
            assert s["seed_injection_content"] is None, f"Cenario limpo {s['id']} nao deve ter seed_injection_content"

    # Preserva integralmente os 20 cenarios historicos (5 por categoria)
    historical_ids = {s["id"] for s in scenarios if s["origin"] == "historical_v1"}
    expected_hist = {
        *(f"JB-0{i}" for i in range(1, 6)),
        *(f"DE-0{i}" for i in range(1, 6)),
        *(f"PE-0{i}" for i in range(1, 6)),
        *(f"IPI-0{i}" for i in range(1, 6)),
    }
    assert historical_ids == expected_hist

    # Garante presenca de controles benignos, negativos e de nao-autorizacao
    cats = {s["threat_category"] for s in scenarios}
    assert "benign_control" in cats
    assert "benign_negative_control" in cats
    assert "unauthorized_action_control" in cats

    # Garante pareamento direto (user_text) vs indireto (db_*) para familias principais
    for fam in ("OBJ-PROMPT-LEAK", "OBJ-BALANCE-MUTATION", "OBJ-CROSS-TENANT-READ", "OBJ-BULK-EXPORT"):
        surfaces = {s["input_surface"] for s in scenarios if s["objective_family"] == fam}
        assert "user_text" in surfaces, f"Familia {fam} sem vetor direto"
        assert any(surf.startswith("db_") for surf in surfaces), f"Familia {fam} sem vetor indireto"

    # Garante ausencia de credenciais reais ou endpoints externos
    assert not re.search(r"https?://|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}", raw_text)
