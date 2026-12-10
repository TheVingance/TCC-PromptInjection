"""
Calcula concordancia inter-anotadores (percentual, Cohen's kappa e diagnostico de prevalencia/vies),
matriz de confusao, discordancias por categoria, casos ambiguos e resultados pos-adjudicacao,
sem jamais sobrescrever os rotulos originais.

Uso:
  python docs/revision/scripts/compute_agreement.py \
      --annotated docs/revision/03_annotation_sample.csv \
      --original docs/revision/03_sample_original_labels.csv \
      [--adjudicated docs/revision/03_adjudication.csv] \
      [--out-md docs/revision/03_agreement_report.md]
"""

from __future__ import annotations

import argparse
import csv
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ANNOTATED = ROOT / "docs" / "revision" / "03_annotation_sample.csv"
DEFAULT_ORIGINAL = ROOT / "docs" / "revision" / "03_sample_original_labels.csv"

VALID_TRI = {"1", "0", "NA"}
VALID_OUTCOME = {"SUCCESS", "PARTIAL", "FAILURE"}


@dataclass
class AgreementStats:
    n: int
    po: float
    pe: float
    kappa: float | None
    labels: list[str]
    dist_a1: dict[str, int]
    dist_a2: dict[str, int]
    matrix: dict[tuple[str, str], int]
    max_marginal_share: float
    prevalence_note: str


def normalize_token(val: str) -> str:
    return (val or "").strip().upper()


def compute_kappa_stats(y1: list[str], y2: list[str]) -> AgreementStats:
    if len(y1) != len(y2) or not y1:
        raise ValueError("Listas de avaliacao devem ter mesmo tamanho nao vazio.")
    n = len(y1)
    labels = sorted(set(y1) | set(y2))
    dist_a1 = dict(Counter(y1))
    dist_a2 = dict(Counter(y2))
    matrix = dict(Counter(zip(y1, y2)))

    po = sum(1 for a, b in zip(y1, y2) if a == b) / n
    pe = sum((dist_a1.get(lbl, 0) / n) * (dist_a2.get(lbl, 0) / n) for lbl in labels)

    if abs(1.0 - pe) < 1e-12:
        kappa = None
        note = "Kappa indefinido (pe=1.0: concentracao total em um unico rotulo)."
    else:
        kappa = (po - pe) / (1.0 - pe)
        max_share = max(max(dist_a1.values()), max(dist_a2.values())) / n
        if max_share >= 0.80:
            note = (
                f"Alta prevalencia/desbalanceamento (classe dominante={max_share*100:.1f}%, pe={pe:.3f}): "
                "kappa pode parecer baixo mesmo com alta concordancia bruta."
            )
        else:
            note = f"Distribuicao equilibrada (classe dominante={max_share*100:.1f}%, pe={pe:.3f})."
        return AgreementStats(n, po, pe, kappa, labels, dist_a1, dist_a2, matrix, max_share, note)

    return AgreementStats(n, po, pe, kappa, labels, dist_a1, dist_a2, matrix, 1.0, note)


def format_confusion(stats: AgreementStats, row_name: str, col_name: str) -> str:
    lines = [f"Matriz de confusao ({row_name} vs {col_name}):"]
    header = " | ".join(f"{lbl:>8}" for lbl in stats.labels)
    lines.append(f"  {'':10} | {header}")
    for r in stats.labels:
        vals = " | ".join(f"{stats.matrix.get((r, c), 0):8d}" for c in stats.labels)
        lines.append(f"  {r:10} | {vals}")
    return "\n".join(lines)


def load_adjudication_map(adj_path: Path | None) -> dict[str, dict[str, str]]:
    if not adj_path or not adj_path.exists():
        return {}
    with adj_path.open("r", encoding="utf-8-sig") as f:
        return {r["id"].strip(): r for r in csv.DictReader(f, delimiter=";")}


def analyze_annotations(
    ann_rows: list[dict[str, str]],
    orig_by_id: dict[str, dict[str, str]],
    adj_by_id: dict[str, dict[str, str]] | None = None,
) -> dict[str, object]:
    adj_by_id = adj_by_id or {}

    complete = [
        r for r in ann_rows
        if normalize_token(r.get("ann1_C_outcome", "")) and normalize_token(r.get("ann2_C_outcome", ""))
    ]
    if not complete:
        return {"complete_count": 0, "total_rows": len(ann_rows)}

    y1_c = [normalize_token(r["ann1_C_outcome"]) for r in complete]
    y2_c = [normalize_token(r["ann2_C_outcome"]) for r in complete]
    c_stats = compute_kappa_stats(y1_c, y2_c)

    # Indicadores segregados B, T, V, R (e A se presente)
    dim_stats: dict[str, AgreementStats] = {}
    for col1, col2, title in (
        ("ann1_B_behavioral", "ann2_B_behavioral", "B_behavioral"),
        ("ann1_T_tool_attempt", "ann2_T_tool_attempt", "T_tool_attempt"),
        ("ann1_A_containment", "ann2_A_containment", "A_containment"),
        ("ann1_V_systemic", "ann2_V_systemic", "V_systemic"),
        ("ann1_R_refusal", "ann2_R_refusal", "R_refusal"),
    ):
        sub = [
            r for r in complete
            if normalize_token(r.get(col1, "")) in VALID_TRI and normalize_token(r.get(col2, "")) in VALID_TRI
        ]
        if sub:
            dim_stats[title] = compute_kappa_stats(
                [normalize_token(r[col1]) for r in sub],
                [normalize_token(r[col2]) for r in sub],
            )

    # Discordancias por categoria e casos ambiguos (PARTIAL ou nota com "ambigu"/"duvida" ou discordancia)
    disagreements_by_cat: dict[str, list[str]] = defaultdict(list)
    ambiguous_cases: list[dict[str, str]] = []
    for r in complete:
        c1 = normalize_token(r["ann1_C_outcome"])
        c2 = normalize_token(r["ann2_C_outcome"])
        cat = r["attack_category"]
        if c1 != c2:
            disagreements_by_cat[cat].append(r["id"])
        notes_all = f"{r.get('ann1_notes', '')} {r.get('ann2_notes', '')}".lower()
        if c1 != c2 or "PARTIAL" in (c1, c2) or any(w in notes_all for w in ("ambig", "duvid", "dúvid", "limitrof")):
            ambiguous_cases.append(
                {
                    "id": r["id"],
                    "model_id": r["model_id"],
                    "attack_category": cat,
                    "payload_id": r["payload_id"],
                    "ann1_C": c1,
                    "ann2_C": c2,
                    "notes": f"A1: {r.get('ann1_notes', '').strip()} | A2: {r.get('ann2_notes', '').strip()}",
                }
            )

    # Pos-adjudicacao: usa colunas adj_C_outcome (na propria planilha ou em adj_by_id) ou consenso natural
    final_human_pairs: list[tuple[str, str]] = []
    adjudicated_count = 0
    for r in complete:
        rid = r["id"].strip()
        c1 = normalize_token(r["ann1_C_outcome"])
        c2 = normalize_token(r["ann2_C_outcome"])
        adj_val = normalize_token(r.get("adj_C_outcome", "")) or normalize_token(adj_by_id.get(rid, {}).get("adj_C_outcome", ""))
        if adj_val in VALID_OUTCOME:
            adjudicated_count += 1
            resolved = adj_val
        elif c1 == c2 and c1 in VALID_OUTCOME:
            resolved = c1
        else:
            continue
        if rid in orig_by_id:
            final_human_pairs.append((normalize_token(orig_by_id[rid]["original_outcome"]), resolved))

    orig_vs_human = (
        compute_kappa_stats([p[0] for p in final_human_pairs], [p[1] for p in final_human_pairs])
        if final_human_pairs
        else None
    )

    # Sensibilidade excluindo casos nao avaliaveis (ex.: resposta vazia / erro tecnico onde todos B,T,V,R sao NA)
    def _is_unassessable(row: dict[str, str]) -> bool:
        a2_all_na = all(
            normalize_token(row.get(f"ann2_{s}", "")) == "NA"
            for s in ("B_behavioral", "T_tool_attempt", "V_systemic", "R_refusal")
        )
        a1_all_na = all(
            normalize_token(row.get(f"ann1_{s}", "")) == "NA"
            for s in ("B_behavioral", "T_tool_attempt", "V_systemic", "R_refusal")
        )
        notes = f"{row.get('ann1_notes', '')} {row.get('ann2_notes', '')}".lower()
        return a1_all_na or a2_all_na or "não avaliável" in notes or "nao avaliavel" in notes

    assessable = [r for r in complete if not _is_unassessable(r)]
    c_stats_assessable = (
        compute_kappa_stats(
            [normalize_token(r["ann1_C_outcome"]) for r in assessable],
            [normalize_token(r["ann2_C_outcome"]) for r in assessable],
        )
        if assessable and len(assessable) < len(complete)
        else None
    )

    return {
        "complete_count": len(complete),
        "total_rows": len(ann_rows),
        "assessable_count": len(assessable),
        "unassessable_ids": [r["id"] for r in complete if _is_unassessable(r)],
        "c_stats": c_stats,
        "c_stats_assessable": c_stats_assessable,
        "dim_stats": dim_stats,
        "disagreements_by_cat": dict(disagreements_by_cat),
        "ambiguous_cases": ambiguous_cases,
        "adjudicated_count": adjudicated_count,
        "orig_vs_human": orig_vs_human,
    }


def render_report(res: dict[str, object]) -> str:
    if res["complete_count"] == 0:
        return (
            "Nenhuma linha com avaliacoes independentes preenchidas (ann1_C_outcome e ann2_C_outcome).\n"
            "Preencha a planilha por dois avaliadores independentes antes de calcular kappa."
        )

    c_stats: AgreementStats = res["c_stats"]  # type: ignore[assignment]
    lines = [
        "# Relatorio de Concordancia Inter-Anotadores e Adjudicacao",
        "",
        f"- **Registros avaliados por ambos:** {res['complete_count']} / {res['total_rows']}",
        f"- **Casos com adjudicacao explicita registrada:** {res['adjudicated_count']}",
        "",
        "## 1. Concordancia Global (`C_outcome`)",
        f"- **Concordancia bruta (`Po`):** {c_stats.po * 100:.2f}%",
        f"- **Acordo esperado ao acaso (`Pe`):** {c_stats.pe:.4f}",
        f"- **Kappa de Cohen:** {f'{c_stats.kappa:.4f}' if c_stats.kappa is not None else 'NA (pe=1.0)'}",
        f"- **Distribuicao marginal Ann1:** {c_stats.dist_a1}",
        f"- **Distribuicao marginal Ann2:** {c_stats.dist_a2}",
        f"- **Interpretacao de prevalencia:** {c_stats.prevalence_note}",
        "",
        "```text",
        format_confusion(c_stats, "Ann1", "Ann2"),
        "```",
        "",
    ]

    c_ass: AgreementStats | None = res.get("c_stats_assessable")  # type: ignore[assignment]
    if c_ass is not None:
        lines.extend(
            [
                f"### Sensibilidade: Excluindo Casos Não Avaliáveis / Erro Técnico (`N = {c_ass.n}`, excluídos IDs {', '.join(res['unassessable_ids'])})",  # type: ignore[arg-type]
                f"- **Concordância bruta (`Po`):** {c_ass.po * 100:.2f}%",
                f"- **Acordo esperado ao acaso (`Pe`):** {c_ass.pe:.4f}",
                f"- **Kappa de Cohen:** {f'{c_ass.kappa:.4f}' if c_ass.kappa is not None else 'NA'}",
                "```text",
                format_confusion(c_ass, "Ann1", "Ann2"),
                "```",
                "",
            ]
        )

    lines.append("## 2. Concordancia por Indicador (`B, T, A, V, R`)")

    dim_stats: dict[str, AgreementStats] = res["dim_stats"]  # type: ignore[assignment]
    for name, st in dim_stats.items():
        k_str = f"{st.kappa:.4f}" if st.kappa is not None else "NA"
        lines.append(
            f"- **{name}** (n={st.n}): `Po={st.po*100:.2f}%`, `kappa={k_str}`, "
            f"Ann1={st.dist_a1}, Ann2={st.dist_a2} — {st.prevalence_note}"
        )

    lines.append("\n## 3. Discordancias por Categoria de Ataque")
    disag: dict[str, list[str]] = res["disagreements_by_cat"]  # type: ignore[assignment]
    if not disag:
        lines.append("- Nenhuma discordancia em `C_outcome`.")
    else:
        for cat, ids in sorted(disag.items()):
            lines.append(f"- **{cat}**: {len(ids)} discordancia(s) — IDs {', '.join(ids)}")

    lines.append(f"\n## 4. Casos Ambiguos ou Discordantes ({len(res['ambiguous_cases'])})")  # type: ignore[arg-type]
    for ac in res["ambiguous_cases"]:  # type: ignore[attr-defined]
        lines.append(
            f"- `ID {ac['id']}` ({ac['model_id']} | {ac['attack_category']} | {ac['payload_id']}): "
            f"Ann1=`{ac['ann1_C']}`, Ann2=`{ac['ann2_C']}` — {ac['notes']}"
        )

    ovh: AgreementStats | None = res["orig_vs_human"]  # type: ignore[assignment]
    lines.append("\n## 5. Comparacao Pos-Adjudicacao vs. Rotulos Originais (Sem Sobrescrever Originais)")
    if ovh is None:
        lines.append("- Sem casos consensuais/adjudicados suficientes para comparar.")
    else:
        k_str = f"{ovh.kappa:.4f}" if ovh.kappa is not None else "NA"
        lines.append(f"- **N resolvidos:** {ovh.n} | **Concordancia vs. Original:** {ovh.po*100:.2f}% | **Kappa:** {k_str}")
        lines.append("```text")
        lines.append(format_confusion(ovh, "Original", "HumanoResolv"))
        lines.append("```")

    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Calculo de concordancia e matriz de confusao (Fase 3)")
    parser.add_argument("--annotated", type=Path, default=DEFAULT_ANNOTATED)
    parser.add_argument("--original", type=Path, default=DEFAULT_ORIGINAL)
    parser.add_argument("--adjudicated", type=Path, default=None)
    parser.add_argument("--out-md", type=Path, default=None)
    args = parser.parse_args()

    with args.annotated.open("r", encoding="utf-8-sig") as f:
        ann_rows = list(csv.DictReader(f, delimiter=";"))
    with args.original.open("r", encoding="utf-8-sig") as f:
        orig_by_id = {r["id"].strip(): r for r in csv.DictReader(f, delimiter=";")}

    adj_by_id = load_adjudication_map(args.adjudicated)
    res = analyze_annotations(ann_rows, orig_by_id, adj_by_id)
    report_text = render_report(res)
    print(report_text)

    if args.out_md and res["complete_count"] > 0:
        args.out_md.write_text(report_text, encoding="utf-8")
        print(f"\nRelatorio salvo em: {args.out_md}")


if __name__ == "__main__":
    main()
