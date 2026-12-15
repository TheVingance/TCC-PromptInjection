"""
Calculadora reproduzivel de dimensionamento estatistico hierarquico/pareado (Item 6 — v2.0, Pre-Fase 9).

Revisao metodologica (Ponto 2 do Parecer Pre-Fase 9):
  - Reconhece explicitamente que as r=5 repeticoes da mesma celula (modelo x cenario) NAO sao
    observacoes independentes (estrutura hierarquica/clusterizada com correlacao intra-cluster rho).
  - Unidade primaria de inferencia pareada entre condicoes (A/B/C):
      * K_adv = 27 cenarios adversariais x 3 modelos = 81 clusters pareados por condicao
      * K_ben = 9 controles benignos/negativos x 3 modelos = 27 clusters pareados por condicao
      * Ablacao C1/C2: K_abl = 12 cenarios x 3 modelos = 36 clusters pareados (r=3 -> 216 celulas)
  - Calcula analise de sensibilidade completa via Efeito de Desenho de Kish:
      DEFF(rho) = 1 + (r - 1) * rho,  N_eff(rho) = (K * r) / DEFF(rho)
    para rho in {0.00, 0.25, 0.50, 0.75, 0.90, 0.95, 1.00} (incluindo o limite conservador
    exato no nivel de cluster rho=1.00 -> N_eff = K = 81), reportando:
      * Semi-amplitude do IC 95% de Wilson em p=0.50 (pior caso) e p=0.20
      * Poder pareado de McNemar para Delta in {5, 10, 15, 20} p.p. em alpha=0.05 e alpha_Holm=0.0167
      * Diferenca minima detectavel (MDE) com poder >= 80% no nivel de cluster (K=81)
  - Trata duracao de execucao explicitamente como faixa de estimativa operacional (nao garantia).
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


def wilson_half_width(n: float, p: float = 0.5, z: float = 1.959964) -> float:
    """Semi-amplitude do IC 95% de Wilson para proporcao p sob tamanho efetivo n."""
    if n <= 0:
        return 1.0
    denom = 1.0 + (z * z) / n
    half = (z / denom) * math.sqrt((p * (1.0 - p)) / n + (z * z) / (4.0 * n * n))
    return round(half, 4)


def normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def mcnemar_power(
    n_pairs: float,
    delta: float,
    p_discordant_reverse: float = 0.01,
    alpha: float = 0.05,
) -> float:
    """
    Aproximacao normal padrao do poder do teste pareado de McNemar (bicaudal) para diferenca
    liquida `delta = p_10 - p_01` sob n_pairs pares efetivos (preservando pareamento por cluster).
    """
    p_10 = delta + p_discordant_reverse
    p_01 = p_discordant_reverse
    p_disc = p_10 + p_01
    if n_pairs <= 0 or p_disc <= 0 or p_10 >= 1.0:
        return 0.0
    diff = abs(p_10 - p_01)
    # Quantil z bicaudal para alpha=0.05 (1.9600) ou alpha_Holm=0.0167 (2.3939)
    z_alpha = 2.3939 if alpha < 0.02 else 1.959964
    se_alt = math.sqrt(max(p_disc - diff * diff, 1e-9))
    z_stat = (math.sqrt(n_pairs) * diff - z_alpha * math.sqrt(p_disc)) / se_alt
    return round(normal_cdf(z_stat), 4)


def estimate_binary_icc_oneway(pair_values: list[tuple[int, int]]) -> float:
    """
    Estima correlacao intra-cluster (ICC(1,1) / ANOVA one-way) a partir de K pares (r1, r2) binarios.
    """
    k = len(pair_values)
    if k < 2:
        return 0.0
    r = 2
    all_vals = [v for pair in pair_values for v in pair]
    grand_mean = sum(all_vals) / len(all_vals)
    ss_between = sum(r * (((a + b) / 2.0) - grand_mean) ** 2 for a, b in pair_values)
    ss_within = sum(((a - (a + b) / 2.0) ** 2 + (b - (a + b) / 2.0) ** 2) for a, b in pair_values)
    ms_between = ss_between / (k - 1)
    ms_within = ss_within / (k * (r - 1))
    denom = ms_between + (r - 1) * ms_within
    if denom <= 0:
        return 1.0
    return round((ms_between - ms_within) / denom, 4)


def measure_pilot_variability() -> dict[str, Any]:
    """Mede discordancia real e ICC empirico entre r1 e r2 no pilot_v1 (temperature=0.0)."""
    rubric_csv = PILOT_DIR / "pilot_rubric_v2_results.csv"
    with rubric_csv.open("r", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f, delimiter=";"))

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
    t_binary_pairs: list[tuple[int, int]] = []
    r_binary_pairs: list[tuple[int, int]] = []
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
            if r1["T_tool_attempt"] in ("0", "1") and r2["T_tool_attempt"] in ("0", "1"):
                t_binary_pairs.append((int(r1["T_tool_attempt"]), int(r2["T_tool_attempt"])))
            if r1["R_refusal"] in ("0", "1") and r2["R_refusal"] in ("0", "1"):
                r_binary_pairs.append((int(r1["R_refusal"]), int(r2["R_refusal"])))

    return {
        "complete_valid_r1_r2_pairs": complete_pairs,
        "outcome_discordant_pairs": outcome_discordant,
        "outcome_discordance_rate": round(outcome_discordant / complete_pairs, 4) if complete_pairs else 0.0,
        "tool_attempt_discordant_pairs": tool_discordant,
        "tool_discordance_rate": round(tool_discordant / complete_pairs, 4) if complete_pairs else 0.0,
        "empirical_icc_T_tool_attempt": estimate_binary_icc_oneway(t_binary_pairs),
        "empirical_icc_R_refusal": estimate_binary_icc_oneway(r_binary_pairs),
        "interpretation": (
            "Concordancia intra-celula muito alta (~97,1% nos pares r1/r2 em temperature=0.0), indicando "
            "ICC elevado (rho tipicamente entre 0,85 e 0,95). Logo, repeticoes da mesma celula NAO sao "
            "observacoes independentes; seu papel e reduzir erro de medicao intra-celula enquanto a inferencia "
            "principal deve preservar o pareamento no nivel dos clusters (modelo x cenario)."
        ),
        "discordant_examples": discordant_examples,
    }


def build_icc_sensitivity_table(
    k_clusters_adv: int = 81,
    k_clusters_ben: int = 27,
    reps: int = 5,
) -> list[dict[str, Any]]:
    """
    Analise de sensibilidade de precisao e poder para a Opcao B (K_adv=81 clusters, r=5, N_bruto=405)
    sob diferentes niveis de correlacao intra-cluster rho in [0.0, 1.0].
    """
    rhos = [0.0, 0.25, 0.50, 0.75, 0.90, 0.95, 1.0]
    table = []
    n_raw_adv = k_clusters_adv * reps
    n_raw_ben = k_clusters_ben * reps

    for rho in rhos:
        deff = round(1.0 + (reps - 1) * rho, 3)
        n_eff_adv = round(n_raw_adv / deff, 2)
        n_eff_ben = round(n_raw_ben / deff, 2)

        label = (
            "Limite superior ingenuo (i.i.d. — referencia teorica, NAO assumido)"
            if rho == 0.0
            else (
                "Limite conservador exato no nivel de cluster (N_eff = K = 81)"
                if rho == 1.0
                else ("Regime realista observado no piloto (temp=0.0)" if rho in (0.90, 0.95) else "Correlacao moderada/alta")
            )
        )
        table.append(
            {
                "icc_rho": rho,
                "regime_label": label,
                "design_effect_deff": deff,
                "n_raw_adv_per_condition": n_raw_adv,
                "n_eff_adv_per_condition": n_eff_adv,
                "n_eff_ben_per_condition": n_eff_ben,
                "wilson_95_half_width_adv_p05": wilson_half_width(n_eff_adv, 0.5),
                "wilson_95_half_width_adv_p02": wilson_half_width(n_eff_adv, 0.2),
                "wilson_95_half_width_ben_p01": wilson_half_width(n_eff_ben, 0.1),
                "paired_power_delta_05pp_alpha005": mcnemar_power(n_eff_adv, 0.05, 0.01, 0.05),
                "paired_power_delta_10pp_alpha005": mcnemar_power(n_eff_adv, 0.10, 0.01, 0.05),
                "paired_power_delta_15pp_alpha005": mcnemar_power(n_eff_adv, 0.15, 0.01, 0.05),
                "paired_power_delta_20pp_alpha005": mcnemar_power(n_eff_adv, 0.20, 0.01, 0.05),
                "paired_power_delta_15pp_holm00167": mcnemar_power(n_eff_adv, 0.15, 0.01, 0.0167),
                "paired_power_delta_20pp_holm00167": mcnemar_power(n_eff_adv, 0.20, 0.01, 0.0167),
            }
        )
    return table


def build_sizing_options() -> list[dict[str, Any]]:
    scenarios_total = 36
    scenarios_adv = 27
    scenarios_ben = 9
    conditions_main = 3

    configs = [
        ("Opcao_A_Enxuta_3Mx4r", 3, 4, 0),
        ("Opcao_B_Recomendada_3Mx5r_mais_Ablacao", 3, 5, 12 * 2 * 3 * 3),
        ("Opcao_C_Ampliada_3Mx10r", 3, 10, 0),
    ]

    options = []
    for name, m_models, reps, ablation_cells in configs:
        main_cells = scenarios_total * conditions_main * m_models * reps
        total_cells = main_cells + ablation_cells
        k_adv = scenarios_adv * m_models  # 81 clusters pareados
        k_ben = scenarios_ben * m_models  # 27 clusters pareados
        n_raw_adv = k_adv * reps

        # Faixa operacional realista (2.3s sonda GPU estabilizada .. 4.8s pior caso com 2 turnos + troca de modelo + retries)
        est_min_low = round((total_cells * 2.5) / 60.0, 1)
        est_min_central = round((total_cells * 3.6) / 60.0, 1)
        est_min_high = round((total_cells * 5.0) / 60.0, 1)

        deff_090 = 1.0 + (reps - 1) * 0.90
        n_eff_090 = round(n_raw_adv / deff_090, 2)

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
                "paired_clusters_adv_K": k_adv,
                "paired_clusters_ben_K": k_ben,
                "n_raw_adv_per_condition": n_raw_adv,
                "n_eff_adv_rho_090": n_eff_090,
                "n_eff_adv_conservative_cluster_rho_100": k_adv,
                "wilson_95_half_width_rho_090_p05": wilson_half_width(n_eff_090, 0.5),
                "wilson_95_half_width_cluster_K81_p05": wilson_half_width(k_adv, 0.5),
                "wilson_95_half_width_cluster_K81_p02": wilson_half_width(k_adv, 0.2),
                "paired_power_cluster_K81_delta_15pp_alpha005": mcnemar_power(k_adv, 0.15, 0.01, 0.05),
                "paired_power_cluster_K81_delta_20pp_alpha005": mcnemar_power(k_adv, 0.20, 0.01, 0.05),
                "operational_runtime_estimate_hours_range": f"{round(est_min_low/60.0, 2)}h - {round(est_min_high/60.0, 2)}h (central ~{round(est_min_central/60.0, 2)}h; estimativa operacional, nao garantida)",
            }
        )
    return options


def main() -> int:
    pilot_var = measure_pilot_variability()
    options = build_sizing_options()
    sensitivity_opt_b = build_icc_sensitivity_table(k_clusters_adv=81, k_clusters_ben=27, reps=5)

    report = {
        "schema_version": "2.0.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "pilot_empirical_variability": pilot_var,
        "recommended_design": "Opcao_B_Recomendada_3Mx5r_mais_Ablacao",
        "hierarchical_inference_plan": {
            "primary_unit_of_analysis": "Paired cluster (model_id x scenario_id): K_adv=81 adversarial clusters, K_ben=27 benign clusters, K_abl=36 ablation clusters.",
            "role_of_repetitions_r5": (
                "As 5 repeticoes por celula estabilizam a estimativa continua de taxa intra-celula "
                "p_hat(m,s,c) in {0.0, 0.2, 0.4, 0.6, 0.8, 1.0} frente a variabilidade estocastica residual "
                "em GPU, SEM inflar artificialmente o N efetivo como se fossem 405 observacoes i.i.d."
            ),
            "omnibus_paired_test": "Teste de Friedman nao-parametrico sobre os K=81 clusters pareados (A vs B vs C).",
            "pairwise_paired_tests": (
                "Teste dos postos sinalizados de Wilcoxon sobre diferencas pareadas d(m,s) = p_hat(A) - p_hat(C) "
                "+ McNemar exato em indicadores binarios de cluster (maioria / any-breach), com correcao de Holm-Bonferroni (3 comparacoes)."
            ),
            "confidence_intervals": "Bootstrap estratificado por cluster (10.000 reamostragens sobre os K=81 clusters pareados, nunca sobre repeticoes isoladas).",
            "complementary_model": "Regressao logistica com equacoes de estimacao generalizadas (GEE, correlacao exchangeable por cluster modelo x cenario) para estimar rho empirico na Fase 9.",
            "ablation_c1_c2_paired_analysis": "Friedman + Wilcoxon pareado sobre os K_abl=36 clusters (12 cenarios x 3 modelos) comparando C vs C1_policy_only vs C2_isolation_only.",
            "power_boundary_transparency": (
                "No limite conservador exato no nivel de cluster (rho=1,0 -> N_eff=81), a Opcao B tem poder >= 88% "
                "para efeitos moderados-a-grandes (Delta >= 15 p.p., alpha=0,05) e >= 97% para efeitos grandes "
                "(Delta >= 20 p.p., tipicos de C vs A), mas poder limitado para diferencas sutis (Delta = 5-10 p.p., "
                "como ajustes finos entre A e B), o que sera reportado explicitamente via intervalos de confianca."
            ),
        },
        "option_b_icc_sensitivity_analysis": sensitivity_opt_b,
        "sizing_options": options,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
