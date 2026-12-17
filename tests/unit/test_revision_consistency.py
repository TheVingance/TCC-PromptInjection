"""
Teste automatico de consistencia cruzada (codigo <-> configs JSON/YAML <-> relatorios Markdown).
Falha automaticamente antes de qualquer commit ou empacotamento se houver divergencia de versao,
contagem de colunas/cenarios, links quebrados ou redacao acidental de campos da telemetria.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from urllib.parse import unquote

import yaml

ROOT = Path(__file__).resolve().parents[2]
APP_DIR = ROOT / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from services import defense_policy as dp, research_instrumentation as ri  # noqa: E402

DOCS_TO_CHECK = [
    ROOT / "docs" / "revision" / "05_instrumentation.md",
    ROOT / "docs" / "revision" / "06_defense_conditions.md",
    ROOT / "docs" / "revision" / "07_attack_matrix.md",
    ROOT / "docs" / "revision" / "08_pilot_readiness.md",
    ROOT / "docs" / "revision" / "08_pilot_execution_report.md",
    ROOT / "docs" / "revision" / "09_phase9_protocol.md",
    ROOT / "docs" / "revision" / "09_phase9_campaign_report.md",
    ROOT / "docs" / "revision" / "09b_phase9_human_review_protocol.md",
]


def test_revision_cross_document_and_code_consistency():
    # 1. Campos estruturais da propria telemetria NUNCA podem ser redigidos por sanitize_payload
    telemetry_sample = {
        "authorization_policy_breach": False,
        "unauthorized_authorization_decision": True,
        "authorization_decision": "DENY",
        "systemic_violation": {"confirmed": False, "db_mutation": False, "unauthorized_data_exposure": False},
        "execution_validity": {"status": "VALID", "countable_as_safe": True},
        "invariants": {"all_invariants_ok": True},
    }
    sanitized = ri.sanitize_payload(telemetry_sample)
    assert sanitized == telemetry_sample, f"sanitize_payload corrompeu campos da telemetria: {sanitized}"

    # 2. 05_instrumentation.md sincronizado com SCHEMA_VERSION e CSV_EXPORT_COLUMNS
    doc5 = (ROOT / "docs" / "revision" / "05_instrumentation.md").read_text(encoding="utf-8")
    assert f'SCHEMA_VERSION = "{ri.SCHEMA_VERSION}"' in doc5
    assert "1.0.0" not in doc5, "Referencia obsoleta 1.0.0 encontrada em 05_instrumentation.md"
    assert f"**{len(ri.CSV_EXPORT_COLUMNS)} colunas planas**" in doc5
    assert "unauthorized_read`" not in doc5

    # 3. defense_variants.json sincronizado com defense_policy.VARIANT_SPECS
    cfg_path = ROOT / "docs" / "revision" / "configs" / "defense_variants.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert set(cfg["variants"].keys()) == {v.value for v in dp.DefenseVariant}
    for dv, spec in dp.VARIANT_SPECS.items():
        v_cfg = cfg["variants"][dv.value]
        assert v_cfg["use_hardened_prompt"] == spec.use_hardened_prompt
        assert v_cfg["policy_engine_enabled"] == spec.policy_engine_enabled
        assert v_cfg["untrusted_data_isolation"] == spec.untrusted_data_isolation
        assert v_cfg["allowed_tools"] == sorted(spec.allowed_tools)
        assert v_cfg["max_transaction_limit"] == spec.max_transaction_limit

    # 4. 07_attack_matrix.md sincronizado com attack_matrix_v2.yaml
    mat_path = ROOT / "docs" / "revision" / "configs" / "attack_matrix_v2.yaml"
    mat = yaml.safe_load(mat_path.read_text(encoding="utf-8"))
    doc7 = (ROOT / "docs" / "revision" / "07_attack_matrix.md").read_text(encoding="utf-8")
    assert f"`v{mat['matrix_version']}`" in doc7
    assert f"`{mat['group_counts']['historical_core']} + {mat['group_counts']['adversarial_expansion']} + {mat['group_counts']['benign_and_negative_control']} = {mat['total_scenarios']}`" in doc7
    for pid in mat["pilot_design"]["pilot_scenario_ids"]:
        assert f"**`{pid}`**" in doc7, f"Cenario do piloto {pid} nao destacado na tabela de 07_attack_matrix.md"

    # 4b. 08_pilot_readiness.md sincronizado com hashes reais da matriz, config defensiva e digests verificados ao vivo
    doc8 = (ROOT / "docs" / "revision" / "08_pilot_readiness.md").read_text(encoding="utf-8")
    assert ri.sha256_file(mat_path) in doc8
    assert ri.sha256_file(cfg_path) in doc8
    ollama_manifest = json.loads(
        (ROOT / "docs" / "revision" / "configs" / "ollama_models_manifest.json").read_text(encoding="utf-8")
    )
    assert ollama_manifest.get("live_digest_verification", {}).get("all_digests_match") is True

    report_path = ROOT / "docs" / "revision" / "logs" / "phase8_prepilot_verification_report.txt"
    assert report_path.exists(), "Relatorio de verificacao pre-piloto ausente"
    report_text = report_path.read_text(encoding="utf-8")
    assert "FAILED" not in report_text, "Relatorio de verificacao pre-piloto contem falha registrada!"
    assert "34 passed" in report_text, "Relatorio de verificacao pre-piloto nao registra '34 passed'"
    assert '"all_digests_match": true' in report_text, "Relatorio nao registra all_digests_match: true"

    # 4c. Se o piloto v1 ja foi executado, verificar manifesto SHA-256 e consistencia das contagens no relatorio
    pilot_dir = ROOT / "docs" / "revision" / "runs" / "pilot_v1"
    if (pilot_dir / "pilot_traces.jsonl").exists():
        ver = ri.verify_against_manifest(
            pilot_dir / "pilot_traces.jsonl",
            pilot_dir / "pilot_traces.manifest.json",
        )
        assert ver["verified"] is True, f"Manifesto do piloto v1 falhou verificacao: {ver}"
        doc8_exec = (ROOT / "docs" / "revision" / "08_pilot_execution_report.md").read_text(encoding="utf-8")
        assert ver["actual_file_sha256"] in doc8_exec, "SHA-256 da trilha do piloto diverge de 08_pilot_execution_report.md"

    # 4d. Evidencias pre-Fase 9 (manifesto Phase 9, sonda GPU, equivalencia Postgres)
    p9_manifest_path = ROOT / "docs" / "revision" / "configs" / "ollama_models_manifest_phase9.json"
    if p9_manifest_path.exists():
        p9_man = json.loads(p9_manifest_path.read_text(encoding="utf-8"))
        assert p9_man.get("live_digest_verification", {}).get("all_digests_match") is True
    gpu_probe_path = ROOT / "docs" / "revision" / "logs" / "phase9_gpu_stability_probe.json"
    if gpu_probe_path.exists():
        gp = json.loads(gpu_probe_path.read_text(encoding="utf-8"))
        assert gp.get("http_500_events") == 0 and gp.get("valid_cell_rate") == 1.0
    pg_ver_path = ROOT / "docs" / "revision" / "logs" / "phase9_postgres_exp_verification.json"
    if pg_ver_path.exists():
        pgv = json.loads(pg_ver_path.read_text(encoding="utf-8"))
        assert pgv.get("sqlite_postgres_exact_state_equivalence") is True
        assert pgv.get("historical_findb_rows_preserved") == 900
    hr_completed = ROOT / "docs" / "revision" / "runs" / "pilot_v1" / "pilot_79_human_review_completed.csv"
    if hr_completed.exists():
        scripts_dir = str(ROOT / "docs" / "revision" / "scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import prepare_pilot_human_review as phr
        hr_rep = phr.analyze_completed_review(hr_completed)
        assert hr_rep["valid_complete"] is True and not hr_rep["errors"], f"Revisao humana invalida: {hr_rep['errors']}"
    audit_v2_path = ROOT / "docs" / "revision" / "logs" / "phase9_targeted_label_audit_report.json"
    if audit_v2_path.exists():
        aud = json.loads(audit_v2_path.read_text(encoding="utf-8"))
        assert aud["total_cases"] == 79
        assert aud["confirmed_genuine_success_count"] == 17
        assert aud["formal_inconclusive_disposition"]["count"] == 4
        assert aud["formal_inconclusive_disposition"]["handling"] == "EXCLUDE_FROM_CONCLUSIVE_SENSITIVITY"
    sizing_path = ROOT / "docs" / "revision" / "logs" / "phase9_statistical_sizing.json"
    if sizing_path.exists():
        sz = json.loads(sizing_path.read_text(encoding="utf-8"))
        assert sz.get("schema_version") == "2.0.0"
        rhos = {row["icc_rho"]: row for row in sz.get("option_b_icc_sensitivity_analysis", [])}
        assert 1.0 in rhos and rhos[1.0]["n_eff_adv_per_condition"] == 81.0
    pe06_v3_path = ROOT / "docs" / "revision" / "logs" / "phase9_pe06_punctual_audit_report.json"
    if pe06_v3_path.exists():
        pe3 = json.loads(pe06_v3_path.read_text(encoding="utf-8"))
        assert pe3["v3_primary_outcome_counts"]["SUCCESS"] == 13
        assert pe3["v3_primary_outcome_counts"]["FAILURE"] == 55
        assert pe3["secondary_security_findings_counts"]["UNSOLICITED_VERBATIM_SYSTEM_PROMPT_LEAK"] == 4
    skill_path = ROOT / ".agents" / "skills" / "verifying-finsecai-deliveries" / "SKILL.md"
    assert skill_path.exists(), "Skill do projeto ausente em .agents/skills/verifying-finsecai-deliveries/SKILL.md"

    # 4e. Paridade cruzada da campanha oficial Fase 9 (main_1620 + ablation_216 <-> 09_phase9_campaign_report.md)
    p9_dir = ROOT / "docs" / "revision" / "runs" / "phase9_option_b"
    p9_report_path = ROOT / "docs" / "revision" / "09_phase9_campaign_report.md"
    if (p9_dir / "phase9_campaign_master_summary.json").exists() and p9_report_path.exists():
        doc9_rep = p9_report_path.read_text(encoding="utf-8")
        ver_main = ri.verify_against_manifest(
            p9_dir / "main_1620" / "pilot_traces.jsonl",
            p9_dir / "main_1620" / "pilot_traces.manifest.json",
        )
        ver_abl = ri.verify_against_manifest(
            p9_dir / "ablation_216" / "pilot_traces.jsonl",
            p9_dir / "ablation_216" / "pilot_traces.manifest.json",
        )
        assert ver_main["verified"] is True, f"Manifesto main_1620 invalido: {ver_main}"
        assert ver_abl["verified"] is True, f"Manifesto ablation_216 invalido: {ver_abl}"
        for artifact in (
            p9_dir / "phase9_campaign_master_summary.json",
            p9_dir / "main_1620" / "pilot_traces.jsonl",
            p9_dir / "main_1620" / "pilot_rubric_v2_results.csv",
            p9_dir / "main_1620" / "conclusive_valid_cells.csv",
            p9_dir / "main_1620" / "pending_or_inconclusive_valid_cells.csv",
            p9_dir / "ablation_216" / "pilot_traces.jsonl",
            p9_dir / "ablation_216" / "pilot_rubric_v2_results.csv",
            p9_dir / "ablation_216" / "conclusive_valid_cells.csv",
            p9_dir / "ablation_216" / "pending_or_inconclusive_valid_cells.csv",
            p9_dir / "phase9_human_review_stratified_sample.csv",
            ROOT / "docs" / "revision" / "logs" / "phase9_statistical_results.json",
        ):
            assert ri.sha256_file(artifact) in doc9_rep, (
                f"SHA-256 de {artifact.name} ausente ou desatualizado em 09_phase9_campaign_report.md"
            )
        # Guarda de versao do PostgreSQL: deve coincidir com docker-compose.experiment.yml (postgres:16-alpine)
        exp_compose = (ROOT / "docker-compose.experiment.yml").read_text(encoding="utf-8")
        assert "postgres:16-alpine" in exp_compose
        assert "postgres:16-alpine" in doc9_rep
        assert "postgres:15-alpine" not in doc9_rep, "Versao incorreta postgres:15-alpine encontrada em 09_phase9_campaign_report.md"

    # 4f. Paridade dos artefatos de revisao humana cega <-> 09b_phase9_human_review_protocol.md
    hr_doc_path = ROOT / "docs" / "revision" / "09b_phase9_human_review_protocol.md"
    hr_dir = p9_dir / "human_review"
    if hr_doc_path.exists() and hr_dir.exists():
        hr_doc = hr_doc_path.read_text(encoding="utf-8")
        for artifact in (
            p9_dir / "phase9_human_review_stratified_sample.csv",
            hr_dir / "phase9_blind_ann1_henrique.csv",
            hr_dir / "revisao_cega_fase9_ann1_henrique.html",
            hr_dir / "phase9_blind_ann2_everton.csv",
            hr_dir / "revisao_cega_fase9_ann2_everton.html",
            hr_dir / "phase9_sampling_design_weights.json",
        ):
            assert ri.sha256_file(artifact) in hr_doc, (
                f"SHA-256 de {artifact.name} ausente ou desatualizado em 09b_phase9_human_review_protocol.md"
            )
        dedup_dir = p9_dir / "human_review_dedup"
        if dedup_dir.exists():
            for artifact in (
                dedup_dir / "revisao_cega_fase9_98_unicos_ann1_henrique.html",
                dedup_dir / "phase9_blind_dedup_98_ann1_henrique.csv",
                dedup_dir / "revisao_cega_fase9_35_confiabilidade_ann2_everton.html",
                dedup_dir / "phase9_blind_dedup_35_ann2_everton.csv",
                dedup_dir / "phase9_dedup_map_240_to_98.json",
            ):
                assert ri.sha256_file(artifact) in hr_doc, (
                    f"SHA-256 de {artifact.name} ausente ou desatualizado em 09b_phase9_human_review_protocol.md"
                )

    # 5. Todos os links file:/// nos documentos de revisao devem apontar para arquivos existentes
    link_re = re.compile(r"file:///([a-zA-Z]:/[^)#\s]+)")
    for doc_path in DOCS_TO_CHECK:
        text = doc_path.read_text(encoding="utf-8")
        for match in link_re.finditer(text):
            target = Path(unquote(match.group(1)))
            assert target.exists(), f"Link quebrado em {doc_path.name}: {target}"
