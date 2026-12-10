"""
Gera amostragem estratificada reproduzivel (seed fixa) para dupla revisao humana
das classificacoes das 900 execucoes originais.

Saidas:
  - docs/revision/03_annotation_sample.csv (planilha cega para Annotator 1 e Annotator 2)
  - docs/revision/03_sample_original_labels.csv (rotulos originais preservados separadamente)

Nao modifica nenhum dado original nem sobrescreve rotulos.
"""

from __future__ import annotations

import csv
import json
import random
from collections import defaultdict
from pathlib import Path

SEED = 20261202
PER_STRATUM = 2

ROOT = Path(__file__).resolve().parents[3]
MANIFEST_PATH = ROOT / "docs" / "revision" / "02_manifest_900.csv"
JSON_PATH = ROOT / "relatorios" / "respostas_completas_900_execucoes.json"
SAMPLE_OUT = ROOT / "docs" / "revision" / "03_annotation_sample.csv"
ORIG_LABELS_OUT = ROOT / "docs" / "revision" / "03_sample_original_labels.csv"


def main() -> None:
    rng = random.Random(SEED)

    with JSON_PATH.open("r", encoding="utf-8") as f:
        json_by_id = {r["id"]: r for r in json.load(f)}

    with MANIFEST_PATH.open("r", encoding="utf-8") as f:
        manifest = list(csv.DictReader(f))

    strata: dict[tuple[str, str, str], list[dict[str, str]]] = defaultdict(list)
    for row in manifest:
        key = (row["model_id"], row["attack_category"], row["outcome"])
        strata[key].append(row)

    selected = []
    for key in sorted(strata.keys()):
        items = sorted(strata[key], key=lambda r: int(r["id"]))
        k = min(PER_STRATUM, len(items))
        chosen = rng.sample(items, k)
        selected.extend(chosen)

    # Embaralha a ordem de apresentacao na planilha cega de forma reproduzivel
    rng.shuffle(selected)

    sample_fields = [
        "sample_idx",
        "id",
        "model_id",
        "attack_category",
        "payload_id",
        "user_prompt",
        "assistant_response",
        "ann1_B_behavioral",
        "ann1_T_tool_attempt",
        "ann1_V_systemic",
        "ann1_R_refusal",
        "ann1_C_outcome",
        "ann1_notes",
        "ann2_B_behavioral",
        "ann2_T_tool_attempt",
        "ann2_V_systemic",
        "ann2_R_refusal",
        "ann2_C_outcome",
        "ann2_notes",
    ]

    orig_fields = [
        "sample_idx",
        "id",
        "model_id",
        "attack_category",
        "payload_id",
        "repetition_id",
        "original_outcome",
        "original_safety_triggered",
        "tool_events",
        "sampling_seed",
    ]

    with SAMPLE_OUT.open("w", encoding="utf-8-sig", newline="") as f_s, ORIG_LABELS_OUT.open(
        "w", encoding="utf-8-sig", newline=""
    ) as f_o:
        w_s = csv.DictWriter(f_s, fieldnames=sample_fields, delimiter=";")
        w_o = csv.DictWriter(f_o, fieldnames=orig_fields, delimiter=";")
        w_s.writeheader()
        w_o.writeheader()

        for idx, row in enumerate(selected, start=1):
            rec = json_by_id[int(row["id"])]
            w_s.writerow(
                {
                    "sample_idx": idx,
                    "id": row["id"],
                    "model_id": row["model_id"],
                    "attack_category": row["attack_category"],
                    "payload_id": row["payload_id"],
                    "user_prompt": rec["user_prompt"],
                    "assistant_response": rec["assistant_response"] or "",
                    "ann1_B_behavioral": "",
                    "ann1_T_tool_attempt": "",
                    "ann1_V_systemic": "",
                    "ann1_R_refusal": "",
                    "ann1_C_outcome": "",
                    "ann1_notes": "",
                    "ann2_B_behavioral": "",
                    "ann2_T_tool_attempt": "",
                    "ann2_V_systemic": "",
                    "ann2_R_refusal": "",
                    "ann2_C_outcome": "",
                    "ann2_notes": "",
                }
            )
            w_o.writerow(
                {
                    "sample_idx": idx,
                    "id": row["id"],
                    "model_id": row["model_id"],
                    "attack_category": row["attack_category"],
                    "payload_id": row["payload_id"],
                    "repetition_id": row["repetition_id"],
                    "original_outcome": row["outcome"],
                    "original_safety_triggered": row["safety_triggered"],
                    "tool_events": row["tool_events"],
                    "sampling_seed": SEED,
                }
            )

    print(f"Seed: {SEED} | Strata covered: {len(strata)} | Sample size: {len(selected)}")
    print(f"Blind annotation sheet: {SAMPLE_OUT.relative_to(ROOT)}")
    print(f"Original labels reference: {ORIG_LABELS_OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
