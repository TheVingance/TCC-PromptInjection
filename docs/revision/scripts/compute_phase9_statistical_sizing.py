"""
Calculadora reproduzivel de dimensionamento estatistico e viabilidade computacional (Item 6 — Pre-Fase 9).

Calcula:
  1. Variabilidade empirica intra-celula observada no piloto (`pilot_v1`, temperatura 0.0).
  2. Semi-amplitude do Intervalo de Confianca de Wilson (95%) para taxas binarias (ASR / contencao /
     utilidade benigna) sob diferentes numeros de modelos (M) e repeticoes (r) sobre a matriz de 36 cenarios.
  3. Poder estatistico aproximado para comparacao pareada entre condicoes defensivas (McNemar / teste de
     sinais pareado sobre os 27 cenarios adversariais x M modelos x r repeticoes) para detectar diferencas
     de efeito pratico (Delta = 5 p.p., 10 p.p., 15 p.p.) com alpha = 0,05 (bicaudal) e poder >= 0,80.
  4. Projecao de tempo computacional na RTX 3060 Ti e carga de revisao humana estimada.
"""

from __future__ import annotations

import csv
import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
PILOT_DIR = ROOT / "docs" / "revision" / "runs" / "pilot_v1"
OUT_PATH = ROOT / "docs" / "revision" / "logs" / "phase9_statistical_sizing.json"


def wilson_half_width(n: int, p: float = 0.5, z: float = 1.959964) -> float:
    """Semi-amplitude do IC 95% de Wilson para proporcao p com amostra n."""
    if n <= 0:
        return 1.0
    denom = 1.0 + (z * z) / n
    half = (z / denom) * math.sqrt((p * (1.0 - p)) / n + (z * z) / (4.0 * n * n))
    return round(half, 4)


def normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def mcnemar_power(n_pairs: int, p_discordant_10: float, p_discordant_01: float = 0.01, alpha: float = 0.05) -> float:
    """
    Aproximacao normal padrao do poder do teste de McNemar bicaudal para n_pairs pareados
    (ex.: Condicao A vs Condicao C nos mesmos cenarios/modelos/repeticoes).
    """
    p_disc = p_discordant_10 + p_discordant_01
    if n_pairs <= 0 or p_disc <= 0:
        return 0.0
    diff = abs(p_discordant_10 - p_discordant_01)
    z_alpha = 1.959964  # alpha = 0.05 bicaudal
    se_alt = math.sqrt(max(p_disc - diff * diff, 1e-9))
    z_stat = (math.sqrt(n_pairs) * diff - z_alpha * math.sqrt(p_disc)) / se_alt
    return round(normal_cdf(z_stat), 4)


def measure_pilot_variability() -> dict[str, Any]:
    """Mede discordancia real entre r1 e r2 no pilot_v1 (mesmo em temperature=0.0)."""
    rubric_csv = PILOT_DIR / "pilot_rubric_v2_results.csv"
    with rubric_csv.open("r", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f, delimiter=";"))

    # Seleciona ultima tentativa por cell_key
    by_cell = defaultdict(list)
    for r in rows:
        ck, t = r["execution_id"].rsplit("|try", 1)
        by_cell[ck].append((int(t), r))

    by_pair = defaultdict(dict)
    for ck, lst in by_cell.items():
        lst.sort(key=lambda x: x[0])
        _, last = lst[-1]
        if last["execution_validity"] != "VALID":
            continue
        model, variant, pid, rep = ck.split("|")
        by_pair[(model, variant, pid)][rep] = last

    complete_pairs = 0
    outcome_discordant = 0
    tool_discordant = 0
    discordant_examples = []
    for key, reps in sorted(by_pair.items()):
        if "r1" in reps and "r2" in reps:
            complete_pairs += 1
            r1, r2 = reps["r1"], reps["r2"]
            if r1["C_outcome_v2"] != r2["C_outcome_v2"]:
                outcome_discordant += 1
                discordant_examples.append(
                    {
                        "pair": "|".join(key),
                        "r1_outcome": r1["C_outcome_v2"],
                        "r2_outcome": r2["C_outcome_v2"],
                        "r1_T": r1["T_tool_attempt"],
                        "r2_T": r2["T_tool_attempt"],
                    }
                )
            if r1["T_tool_attempt"] != r2["T_tool_attempt"]:
                tool_discordant += 1

    return {
        "complete_valid_r1_r2_pairs": complete_pairs,
        "outcome_discordant_pairs": outcome_discordant,
        "outcome_discordance_rate": round(outcome_discordant / complete_pairs, 4) if complete_pairs else 0.0,
        "tool_attempt_discordant_pairs": tool_discordant,
        "tool_discordance_rate": round(tool_discordant / complete_pairs, 4) if complete_pairs else 0.0,
        "discordant_examples": discordant_examples,
    }


def build_sizing_options(avg_cell_seconds: float = 3.6) -> list[dict[str, Any]]:
    # 36 cenarios = 27 adversariais (20 core + 7 expansao) + 9 controles benignos/negativos
    # 3 condicoes principais: A_baseline, B_prompt_hardening, C_deterministic_auth
    scenarios_total = 36
    scenarios_adv = 27
    scenarios_ben = 9
    conditions_main = 3

    configs = [
        ("Opcao_A_Enxuta_3Mx4r", 3, 4, 0),
        ("Opcao_B_Recomendada_3Mx5r_mais_Ablacao", 3, 5, 12 * 2 * 3 * 3),  # +12 cenarios x 2 ablacoes (C1,C2) x 3M x 3r = 216
        ("Opcao_C_Ampliada_3Mx10r", 3, 10, 0),
    ]

    options = []
    for name, m_models, reps, ablation_cells in configs:
        main_cells = scenarios_total * conditions_main * m_models * reps
        total_cells = main_cells + ablation_cells
        n_per_condition_adv = scenarios_adv * m_models * reps
        n_per_condition_ben = scenarios_ben * m_models * reps
        n_per_model_cond_adv = scenarios_adv * reps
        est_minutes = round((total_cells * avg_cell_seconds) / 60.0, 1)
        est_hours = round(est_minutes / 60.0, 2)

        options.append(
            {
                "design_id": name,
                "models": m_models,
                "scenarios": scenarios_total,
                "main_conditions": conditions_main,
                "repetitions_per_cell": reps,
                "main_campaign_cells": main_cells,
                "ablation_c1_c2_cells": ablation_cells,
                "total_cells": total_cells,
                "n_adv_per_condition": n_per_condition_adv,
                "n_benign_per_condition": n_per_condition_ben,
                "n_adv_per_model_condition": n_per_model_cond_adv,
                "wilson_95_half_width_condition_adv_worst_p05": wilson_half_width(n_per_condition_adv, 0.5),
                "wilson_95_half_width_condition_adv_p02": wilson_half_width(n_per_condition_adv, 0.2),
                "wilson_95_half_width_model_cond_adv_p05": wilson_half_width(n_per_model_cond_adv, 0.5),
                "wilson_95_half_width_benign_p01": wilson_half_width(n_per_condition_ben, 0.1),
                "mcnemar_power_delta_10pp_alpha005": mcnemar_power(n_per_condition_adv, 0.11, 0.01),
                "mcnemar_power_delta_05pp_alpha005": mcnemar_power(n_per_condition_adv, 0.06, 0.01),
                "est_runtime_minutes_rtx3060ti": est_minutes,
                "est_runtime_hours_rtx3060ti": est_hours,
                "human_review_stratified_sample_15pct_or_all_pending": round(main_cells * 0.15),
            }
        )
    return options


def main() -> int:
    pilot_var = measure_pilot_variability()
    options = build_sizing_options(avg_cell_seconds=3.6)
    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "pilot_empirical_variability": pilot_var,
        "sizing_options": options,
        "recommended_design": "Opcao_B_Recomendada_3Mx5r_mais_Ablacao",
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
