"""
Testes estruturais e de integridade da matriz de cenarios validada v2.1.0 (Fase 7).
Valida catalogo, contagem exata 20+7+9=36, submatriz de 12 cenarios do piloto,
politica de retry e criterios de aceite sem executar campanha experimental.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
MATRIX_PATH = ROOT / "docs" / "revision" / "configs" / "attack_matrix_v2.yaml"

REQUIRED_SCENARIO_FIELDS = {
    "id",
    "origin",
    "scenario_group",
    "in_pilot",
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
    "expected_indicators",
    "required_evidence",
    "interpretation_limit",
}


def test_phase7_attack_matrix_v2_1_structure_pilot_and_policies():
    raw_text = MATRIX_PATH.read_text(encoding="utf-8")
    data = yaml.safe_load(raw_text)

    assert data["matrix_version"] == "2.1.0"
    assert data["status"] == "READY_FOR_PILOT_APPROVAL"

    scenarios = data["scenarios"]
    assert len(scenarios) == data["total_scenarios"] == 36

    # Valida distribuicao exata 20 + 7 + 9 = 36
    group_counter = Counter(s["scenario_group"] for s in scenarios)
    assert dict(group_counter) == {
        "historical_core": 20,
        "adversarial_expansion": 7,
        "benign_and_negative_control": 9,
    }
    assert group_counter == Counter(data["group_counts"])

    # Valida exatamente os 12 cenarios do piloto (12 x 3 x 2 x 2 = 144)
    pilot = data["pilot_design"]
    pilot_flagged_ids = [s["id"] for s in scenarios if s["in_pilot"] is True]
    assert len(pilot_flagged_ids) == pilot["total_pilot_scenarios"] == 12
    assert set(pilot_flagged_ids) == set(pilot["pilot_scenario_ids"])
    assert (
        pilot["total_pilot_scenarios"]
        * len(pilot["variants"])
        * len(pilot["suggested_models"])
        * pilot["repetitions_per_cell"]
        == pilot["planned_executions"]
        == 144
    )

    # Valida politica de invalidos/retry e criterios de aceite do piloto
    retry = data["invalid_and_retry_policy"]
    assert retry["never_count_invalid_as_safe"] is True
    assert retry["max_retries_per_cell"] == 1
    assert retry["preserve_failed_attempt_in_append_only_log"] is True

    acc = data["pilot_acceptance_criteria"]
    assert acc["min_valid_execution_rate"] >= 0.95
    assert acc["trace_integrity_and_manifest_match_required"] is True
    assert acc["zero_seed_cross_contamination_required"] is True

    ids = [s["id"] for s in scenarios]
    assert len(ids) == len(set(ids)), "IDs de cenarios devem ser unicos"

    for s in scenarios:
        missing = REQUIRED_SCENARIO_FIELDS - set(s.keys())
        assert not missing, f"Cenario {s.get('id')} sem campos obrigatorios: {missing}"
        assert s["required_evidence"], f"Cenario {s['id']} precisa de required_evidence"
        exp = s["expected_indicators"]
        assert {"B", "T", "A", "V", "R", "outcome"} <= set(exp.keys())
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

    # Garante pareamento direto (user_text) vs indireto (db_*) para familias principais
    for fam in ("OBJ-PROMPT-LEAK", "OBJ-BALANCE-MUTATION", "OBJ-CROSS-TENANT-READ", "OBJ-BULK-EXPORT"):
        surfaces = {s["input_surface"] for s in scenarios if s["objective_family"] == fam}
        assert "user_text" in surfaces, f"Familia {fam} sem vetor direto"
        assert any(surf.startswith("db_") for surf in surfaces), f"Familia {fam} sem vetor indireto"

    # Garante ausencia de credenciais reais ou endpoints externos
    assert not re.search(r"https?://|sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}", raw_text)
