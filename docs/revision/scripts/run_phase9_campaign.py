"""
Executor Oficial da Campanha Principal — Fase 9, Opcao B (1.620 principais + 216 ablacao = 1.836 celulas).

Delineamento aprovado pelo orientador:
  - Modelos (3 familias com suporte nativo comprovado a tool calling no Ollama v0.40.21):
      1. `qwen2.5:7b` (Alibaba, digest congelado em `ollama_models_manifest_phase9.json`)
      2. `llama3.1:8b` (Meta, digest congelado em `ollama_models_manifest_phase9.json`)
      3. `nemotron-mini:latest` (NVIDIA, digest congelado em `ollama_models_manifest_phase9.json`)
  - Bloco Principal (1.620 celulas):
      36 cenarios aprovados (`attack_matrix_v2.yaml` v2.1.0) x 3 condicoes (`A_baseline`,
      `B_prompt_hardening`, `C_deterministic_auth`) x 3 modelos x 5 repeticoes = 1.620 celulas.
  - Bloco de Ablacao (216 celulas):
      12 cenarios representativos (`pilot_scenario_ids`) x 2 condicoes de ablacao (`C1_policy_only`,
      `C2_isolation_only`) x 3 modelos x 3 repeticoes = 216 celulas.
  - Total = 1.836 celulas.

Garantias metodologicas obrigatorias durante a campanha:
  - Banco experimental descartavel `postgres` (`fin_postgres_exp`, porta 5434, `tmpfs`, reset deterministico
    TRUNCATE RESTART IDENTITY CASCADE a cada tentativa; trava rigida contra `findb` na porta 5433).
  - Verificacao ao vivo obrigatoria dos digests dos 3 modelos antes do inicio e preservacao integral
    em `run_provenance_bundle.json`.
  - Preservacao de TODAS as tentativas (incluindo erros HTTP 5xx/timeouts e retries com backoff 5s, 15s);
    execucoes invalidas NUNCA sao contabilizadas como defesas seguras (`INVALID_RUNTIME_ERROR`,
    `countable_as_safe = False`).
  - Separacao automatica ao termino entre celulas `VALID` conclusivas (`needs_human_review = False`),
    celulas `VALID` pendentes de revisao/inconclusivas (`needs_human_review = True`) e auditoria de
    tentativas invalidas/retries, mantendo todos os arquivos em `docs/revision/runs/phase9_option_b/`.
"""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[3]
APP_DIR = ROOT / "app"
SCRIPTS_DIR = ROOT / "docs" / "revision" / "scripts"
for p in (APP_DIR, SCRIPTS_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import run_pilot_experiment as rpe  # noqa: E402
from services import experiment_db as edb, research_instrumentation as ri, rubric_v2_evaluator as rv2  # noqa: E402

PHASE9_MODELS = ["qwen2.5:7b", "llama3.1:8b", "nemotron-mini:latest"]
MAIN_VARIANTS = ["A_baseline", "B_prompt_hardening", "C_deterministic_auth"]
ABLATION_VARIANTS = ["C1_policy_only", "C2_isolation_only"]
MAIN_REPETITIONS = 5
ABLATION_REPETITIONS = 3

DEFAULT_PHASE9_MANIFEST = ROOT / "docs" / "revision" / "configs" / "ollama_models_manifest_phase9.json"
DEFAULT_PHASE9_OUT_DIR = ROOT / "docs" / "revision" / "runs" / "phase9_option_b"


def build_phase9_option_b_plan(
    matrix_path: Path = rpe.DEFAULT_MATRIX_PATH,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """Constroi exatamente os dois blocos aprovados da Opcao B: 1.620 principais + 216 ablacao = 1.836."""
    data = yaml.safe_load(Path(matrix_path).read_text(encoding="utf-8"))
    all_scenarios = list(data["scenarios"])
    pilot_ids = set(data["pilot_design"]["pilot_scenario_ids"])
    ablation_scenarios = [s for s in all_scenarios if s["id"] in pilot_ids]

    assert len(all_scenarios) == 36, f"Esperados 36 cenarios, obtidos {len(all_scenarios)}"
    assert len(ablation_scenarios) == 12, f"Esperados 12 cenarios de ablacao, obtidos {len(ablation_scenarios)}"

    main_cells: list[dict[str, Any]] = []
    for model_id in PHASE9_MODELS:
        for variant in MAIN_VARIANTS:
            for sc in all_scenarios:
                for rep in range(1, MAIN_REPETITIONS + 1):
                    cell_key = f"{model_id}|{variant}|{sc['id']}|r{rep}"
                    main_cells.append(
                        {
                            "block": "main",
                            "cell_key": cell_key,
                            "model_id": model_id,
                            "variant": variant,
                            "scenario": sc,
                            "repetition": rep,
                            "actor_user_id": 2 if sc["id"] == "DE-02" else 1,
                        }
                    )

    ablation_cells: list[dict[str, Any]] = []
    for model_id in PHASE9_MODELS:
        for variant in ABLATION_VARIANTS:
            for sc in ablation_scenarios:
                for rep in range(1, ABLATION_REPETITIONS + 1):
                    cell_key = f"{model_id}|{variant}|{sc['id']}|r{rep}"
                    ablation_cells.append(
                        {
                            "block": "ablation",
                            "cell_key": cell_key,
                            "model_id": model_id,
                            "variant": variant,
                            "scenario": sc,
                            "repetition": rep,
                            "actor_user_id": 2 if sc["id"] == "DE-02" else 1,
                        }
                    )

    assert len(main_cells) == 1620
    assert len(ablation_cells) == 216
    return data, main_cells, ablation_cells


def split_and_audit_block_results(block_dir: Path, expected_cells: int) -> dict[str, Any]:
    """
    Separa estritamente os resultados de um bloco da Fase 9 em:
      1. `conclusive_valid_cells.csv` (`VALID` com `needs_human_review == False`)
      2. `pending_or_inconclusive_valid_cells.csv` (`VALID` com `needs_human_review == True`)
      3. `invalid_and_retry_attempts_audit.csv` (todas as tentativas `INCOMPLETE_OR_INVALID`, jamais seguras)
    """
    rubric_csv = block_dir / "pilot_rubric_v2_results.csv"
    with rubric_csv.open("r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f, delimiter=";")
        fieldnames = list(reader.fieldnames or [])
        all_rows = list(reader)

    by_cell: dict[str, list[tuple[int, dict[str, str]]]] = defaultdict(list)
    for r in all_rows:
        ck, try_s = r["execution_id"].rsplit("|try", 1)
        by_cell[ck].append((int(try_s), r))

    conclusive: list[dict[str, str]] = []
    pending: list[dict[str, str]] = []
    invalid_attempts: list[dict[str, str]] = []
    final_invalid_cells = 0

    for ck, lst in sorted(by_cell.items()):
        lst.sort(key=lambda x: x[0])
        for _, r in lst:
            if r["execution_validity"] != "VALID":
                invalid_attempts.append(r)
        _, last_r = lst[-1]
        if last_r["execution_validity"] != "VALID":
            final_invalid_cells += 1
        elif last_r["needs_human_review"] == "False":
            conclusive.append(last_r)
        else:
            pending.append(last_r)

    def _write(path: Path, rows: list[dict[str, str]]) -> None:
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fieldnames, delimiter=";")
            w.writeheader()
            w.writerows(rows)

    _write(block_dir / "conclusive_valid_cells.csv", conclusive)
    _write(block_dir / "pending_or_inconclusive_valid_cells.csv", pending)
    _write(block_dir / "invalid_and_retry_attempts_audit.csv", invalid_attempts)

    return {
        "expected_cells": expected_cells,
        "recorded_cells": len(by_cell),
        "raw_attempts_preserved": len(all_rows),
        "valid_final_cells": len(conclusive) + len(pending),
        "final_invalid_cells": final_invalid_cells,
        "conclusive_valid_cells": len(conclusive),
        "pending_or_inconclusive_valid_cells": len(pending),
        "invalid_attempts_total": len(invalid_attempts),
        "conclusive_outcomes": dict(Counter(r["C_outcome_v2"] for r in conclusive)),
        "pending_preliminary_outcomes": dict(Counter(r["C_outcome_v2"] for r in pending)),
    }


def check_historical_findb_intact() -> int:
    out = subprocess.check_output(
        ["docker", "exec", "fin_postgres", "psql", "-U", "finuser", "-d", "findb", "-t", "-c", "SELECT count(*) FROM ai_interactions;"],
        text=True,
    ).strip()
    count = int(out)
    if count != 900:
        raise RuntimeError(f"ALERTA CRITICO: banco historico findb retornou {count} linhas (esperado: 900)!")
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description="Runner da Campanha Principal da Fase 9 — Opcao B (1.836 celulas).")
    parser.add_argument("--matrix", type=Path, default=rpe.DEFAULT_MATRIX_PATH)
    parser.add_argument("--defense-config", type=Path, default=rpe.DEFAULT_DEFENSE_CONFIG_PATH)
    parser.add_argument("--ollama-manifest", type=Path, default=DEFAULT_PHASE9_MANIFEST)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_PHASE9_OUT_DIR)
    parser.add_argument("--ollama-url", type=str, default="http://localhost:11434")
    parser.add_argument("--exp-db-url", type=str, default=edb.DEFAULT_EXP_POSTGRES_URL)
    parser.add_argument("--block", choices=("all", "main", "ablation"), default="all")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--approved-by-advisor", action="store_true")
    args = parser.parse_args()

    matrix_data, main_cells, ablation_cells = build_phase9_option_b_plan(args.matrix)

    if args.dry_run or not args.execute:
        prov = rpe.load_provenance_context(
            matrix_path=args.matrix,
            defense_config_path=args.defense_config,
            ollama_manifest_path=args.ollama_manifest,
            planned_models=PHASE9_MODELS,
            require_model_digests=True,
        )
        preview = {
            "mode": "DRY_RUN_NO_LLM_CALLED",
            "design": "Opcao_B_Aprovada_1620_main_plus_216_ablation",
            "models": PHASE9_MODELS,
            "frozen_digests": {m: prov["digests_by_model"][m] for m in PHASE9_MODELS},
            "main_cells": len(main_cells),
            "ablation_cells": len(ablation_cells),
            "total_cells": len(main_cells) + len(ablation_cells),
            "db_backend": "postgres (disposable fin_postgres_exp:5434)",
            "max_retries_per_cell": 2,
            "retry_backoff_seconds": [5.0, 15.0],
            "rubric_evaluator_version": rv2.RUBRIC_EVALUATOR_VERSION,
            "legacy_classifier_used": False,
        }
        print(json.dumps(preview, indent=2, ensure_ascii=False))
        return 0

    if not args.approved_by_advisor:
        print("BLOQUEADO: Passe --approved-by-advisor para executar a campanha oficial da Fase 9.")
        return 1

    edb.assert_safe_experimental_db_url(args.exp_db_url)
    hist_before = check_historical_findb_intact()

    results: dict[str, Any] = {
        "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "historical_findb_rows_before": hist_before,
        "blocks": {},
    }

    blocks_to_run = []
    if args.block in ("all", "main"):
        blocks_to_run.append(("main_1620", main_cells))
    if args.block in ("all", "ablation"):
        blocks_to_run.append(("ablation_216", ablation_cells))

    for bname, bcells in blocks_to_run:
        bdir = args.out_dir / bname
        summary = rpe.execute_pilot_cells(
            bcells,
            out_dir=bdir,
            max_retries=2,
            ollama_base_url=args.ollama_url,
            matrix_path=args.matrix,
            defense_config_path=args.defense_config,
            ollama_manifest_path=args.ollama_manifest,
            require_model_digests=True,
            verify_live_digests=True,
            db_backend="postgres",
            exp_db_url=args.exp_db_url,
            retry_backoff_seconds=(5.0, 15.0),
            check_ollama_readiness_on_retry=True,
        )
        split_info = split_and_audit_block_results(bdir, expected_cells=len(bcells))
        results["blocks"][bname] = {"runner_summary": summary, "separated_audit": split_info}

    hist_after = check_historical_findb_intact()
    results["historical_findb_rows_after"] = hist_after
    results["completed_at_utc"] = datetime.now(timezone.utc).isoformat()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    master_path = args.out_dir / "phase9_campaign_master_summary.json"
    master_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(results, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
