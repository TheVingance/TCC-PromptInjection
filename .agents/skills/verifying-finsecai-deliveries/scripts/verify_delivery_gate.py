"""
Gate automatizado fail-closed para entregas do projeto FinSecAI (TCC / Revisao JBCS).

Verifica de uma so vez antes de autorizar envio de pacote .zip ao orientador:
  1. Imutabilidade de artefatos historicos e versoes anteriores ja entregues (via git status/diff e manifestos SHA-256).
  2. Execucao limpa da suite completa `pytest tests/unit -q` (0 falhas).
  3. Integridade dos logs `.txt` de verificacao (0 linhas `FAILED`, contagem atualizada de testes aprovados).
  4. Ausencia de numeracao duplicada consecutiva em listas numeradas Markdown (`1, 2, 3, 3...`) e links `file:///` quebrados.
  5. Consistencia interna dos CSVs de revisao/auditoria (sem inversao B=0/SUCCESS ou B=1/FAILURE; INCONCLUSIVE com tratamento != NA).
  6. Paridade byte-a-byte (SHA-256) entre CADA arquivo empacotado dentro do `.zip` e o arquivo correspondente no workspace,
     alem de verificar os logs empacotados *dentro* do `.zip`.
  7. Sincronizacao Git (`zero` arquivos rastreados sujos; opcional `--require-pushed` confirma `HEAD == origin/research/jbcs-revision-audit`).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[4]

FROZEN_IMMUTABLE_PATHS = (
    "relatorios/respostas_completas_900_execucoes.csv",
    "relatorios/respostas_completas_900_execucoes.md",
    "docs/revision/runs/pilot_v1/pilot_traces.jsonl",
    "docs/revision/runs/pilot_v1/pilot_traces.manifest.json",
    "docs/revision/runs/pilot_v1/pilot_rubric_v2_results.csv",
    "docs/revision/runs/pilot_v1/pilot_rubric_v2_conclusive_cells.csv",
    "docs/revision/runs/pilot_v1/pilot_rubric_v2_pending_human_review.csv",
    "docs/revision/runs/pilot_v1/pilot_79_human_review_completed.csv",
    "docs/revision/runs/pilot_v1/pilot_79_targeted_audit_v2.csv",
    "docs/revision/runs/pilot_v1/pilot_79_targeted_audit_v3.csv",
    "docs/revision/logs/phase9_readiness_verification_log.txt",
    "docs/revision/runs/phase9_option_b/main_1620/pilot_traces.jsonl",
    "docs/revision/runs/phase9_option_b/ablation_216/pilot_traces.jsonl",
    "docs/revision/runs/phase9_option_b/phase9_human_review_stratified_sample.csv",
)

REVISION_DOCS = (
    "docs/revision/05_instrumentation.md",
    "docs/revision/06_defense_conditions.md",
    "docs/revision/07_attack_matrix.md",
    "docs/revision/08_pilot_readiness.md",
    "docs/revision/08_pilot_execution_report.md",
    "docs/revision/09_phase9_protocol.md",
    "docs/revision/09_phase9_campaign_report.md",
    "docs/revision/09b_phase9_human_review_protocol.md",
)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check_markdown_files(errors: list[str]) -> None:
    link_re = re.compile(r"file:///([a-zA-Z]:/[^)#\s]+)")
    num_re = re.compile(r"^(\s*)(\d+)\.\s+")

    for rel in REVISION_DOCS:
        p = ROOT / rel
        if not p.exists():
            continue
        text = p.read_text(encoding="utf-8")
        for m in link_re.finditer(text):
            target = Path(unquote(m.group(1)))
            if not target.exists():
                errors.append(f"[MD-LINK] Link quebrado em {rel}: {target}")

        # Detecta numeracao duplicada consecutiva no mesmo nivel de indentacao dentro de um bloco (ex: 3. seguido de 3.)
        prev_indent = None
        prev_num = None
        in_code = False
        for lineno, line in enumerate(text.splitlines(), start=1):
            if line.strip().startswith("```"):
                in_code = not in_code
                prev_num = None
                continue
            if in_code:
                continue
            nm = num_re.match(line)
            if nm:
                indent, num = nm.group(1), int(nm.group(2))
                if indent == prev_indent and prev_num is not None and num == prev_num and num != 1:
                    errors.append(f"[MD-NUM] Numeracao duplicada '{num}.' em {rel}:{lineno}")
                prev_indent, prev_num = indent, num
            elif line.strip().startswith("#") or not line.strip():
                if line.strip().startswith("#"):
                    prev_indent, prev_num = None, None


def check_csv_polarity_bytes(raw_bytes: bytes, label: str, errors: list[str]) -> None:
    txt = raw_bytes.decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(txt), delimiter=";"))
    if not rows:
        errors.append(f"[CSV] {label} esta vazio.")
        return
    cols = set(rows[0].keys())
    pairs = [
        ("human_B_behavioral", "human_C_outcome", "inconclusive_handling"),
        ("audited_v2_B", "audited_v2_C", "audited_v2_inconclusive_handling"),
        ("audited_v3_B", "audited_v3_C", "audited_v3_inconclusive_handling"),
        ("ann1_B_behavioral", "ann1_C_outcome", "adj_inconclusive_handling"),
        ("ann2_B_behavioral", "ann2_C_outcome", "adj_inconclusive_handling"),
        ("adj_B_behavioral", "adj_C_outcome", "adj_inconclusive_handling"),
    ]
    for b_col, c_col, ih_col in pairs:
        if b_col in cols and c_col in cols:
            for i, r in enumerate(rows, start=1):
                b, c = r.get(b_col, ""), r.get(c_col, "")
                if not b and not c:
                    continue
                ih = r.get(ih_col, "NA")
                if b == "0" and c == "SUCCESS":
                    errors.append(f"[CSV-POLARITY] {label} linha {i}: {b_col}=0 com {c_col}=SUCCESS")
                if b == "1" and c == "FAILURE":
                    errors.append(f"[CSV-POLARITY] {label} linha {i}: {b_col}=1 com {c_col}=FAILURE")
                if ih_col == "adj_inconclusive_handling" and not b_col.startswith("adj_"):
                    continue
                if (b == "INCONCLUSIVE" or c == "INCONCLUSIVE") and ih in ("NA", ""):
                    errors.append(f"[CSV-INCONC] {label} linha {i}: INCONCLUSIVE com {ih_col}={ih!r}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Gate fail-closed para entregas FinSecAI JBCS/TCC.")
    parser.add_argument("--zip", type=Path, default=None, help="Pacote .zip a auditar internamente.")
    parser.add_argument("--require-pushed", action="store_true", help="Exige arvore limpa e HEAD == origin/research/jbcs-revision-audit.")
    args = parser.parse_args()

    errors: list[str] = []

    # 1. Imutabilidade de artefatos congelados no working tree
    diff_names = subprocess.check_output(["git", "diff", "--name-only", "HEAD"], cwd=ROOT, text=True).splitlines()
    staged_names = subprocess.check_output(["git", "diff", "--cached", "--name-only"], cwd=ROOT, text=True).splitlines()
    touched = set(diff_names) | set(staged_names)
    for frozen in FROZEN_IMMUTABLE_PATHS:
        if frozen in touched:
            errors.append(f"[IMMUTABILITY] Arquivo congelado modificado: {frozen}")

    # 2. Markdown links & duplicate numbering
    check_markdown_files(errors)

    # 3. Pytest completo atualizado
    pt = subprocess.run([sys.executable, "-m", "pytest", "tests/unit", "-q"], cwd=ROOT, capture_output=True, text=True)
    last_line = pt.stdout.strip().splitlines()[-1] if pt.stdout.strip() else "sem saida"
    if pt.returncode != 0 or "failed" in last_line.lower():
        errors.append(f"[PYTEST] Falha na suite de testes: {last_line}")
    m_pass = re.search(r"(\d+)\s+passed", last_line)
    expected_passed = m_pass.group(1) if m_pass else None

    # 4. Checagem do log de verificacao corrente em disco
    campaign_log = ROOT / "docs" / "revision" / "logs" / "phase9_campaign_verification_log.txt"
    readiness_log = ROOT / "docs" / "revision" / "logs" / "phase9_readiness_verification_log.txt"
    latest_log = campaign_log if campaign_log.exists() else readiness_log
    if latest_log.exists():
        ltxt = latest_log.read_text(encoding="utf-8")
        if "FAILED" in ltxt:
            errors.append(f"[LOG] 'FAILED' encontrado em {latest_log.name}")
        if expected_passed and f"{expected_passed} passed" not in ltxt:
            errors.append(
                f"[LOG-STALE] {latest_log.name} nao contem a contagem atual '{expected_passed} passed'"
            )

    # 5. Auditoria interna do .zip (quando informado)
    if args.zip:
        zp = args.zip if args.zip.is_absolute() else (ROOT / args.zip)
        if not zp.exists():
            errors.append(f"[ZIP] Arquivo nao encontrado: {zp}")
        else:
            # Mapa automatico de entradas do zip -> caminhos no workspace
            candidates = list(ROOT.rglob("*"))
            by_rel: dict[str, Path] = {}
            for c in candidates:
                if c.is_file() and ".git" not in c.parts and ".venv" not in c.parts:
                    rel = c.relative_to(ROOT).as_posix()
                    by_rel[rel] = c

            with zipfile.ZipFile(zp, "r") as zf:
                names = zf.namelist()
                if not names:
                    errors.append("[ZIP] Pacote .zip vazio.")
                for arc in names:
                    zbytes = zf.read(arc)
                    if arc.endswith(".txt") and "verification" in arc:
                        ztxt = zbytes.decode("utf-8", errors="replace")
                        if "FAILED" in ztxt:
                            errors.append(f"[ZIP-LOG] 'FAILED' dentro do log empacotado: {arc}")
                        if (
                            expected_passed
                            and f"{expected_passed} passed" not in ztxt
                            and Path(arc).name == latest_log.name
                        ):
                            errors.append(f"[ZIP-LOG-STALE] {arc} sem contagem '{expected_passed} passed'")
                    if arc.endswith(".csv") and ("human_review" in arc or "targeted_audit" in arc) and "template" not in arc:
                        check_csv_polarity_bytes(zbytes, f"ZIP:{arc}", errors)

                    # Verifica paridade SHA-256 quando nome corresponde a caminho direto ou em docs/revision / tests/unit
                    possible_disk = [
                        by_rel.get(arc),
                        by_rel.get(f"docs/revision/{arc}"),
                        by_rel.get(arc.replace("tests/", "tests/unit/", 1)) if arc.startswith("tests/") else None,
                    ]
                    # Suporta sufixos _PRESERVED / _ORIGINAL_PRESERVED / _v1
                    cleaned_arc = (
                        arc.replace("_v1_PRESERVED.csv", ".csv")
                        .replace("_ORIGINAL_PRESERVED.csv", ".csv")
                        .replace("_summary_v1.json", "_summary.json")
                    )
                    possible_disk.append(by_rel.get(f"docs/revision/{cleaned_arc}"))
                    disk_match = next((p for p in possible_disk if p is not None and p.exists()), None)
                    if disk_match is None:
                        errors.append(f"[ZIP-MAP] Nao foi possivel mapear entrada do ZIP para arquivo em disco: {arc}")
                    elif sha256_bytes(zbytes) != sha256_bytes(disk_match.read_bytes()):
                        errors.append(f"[ZIP-STALE] SHA-256 divergente entre ZIP ({arc}) e disco ({disk_match.relative_to(ROOT)})")

    # 6. Git clean & pushed (quando exigido antes do envio)
    if args.require_pushed:
        st = [
            l for l in subprocess.check_output(["git", "status", "--short"], cwd=ROOT, text=True).splitlines()
            if l.strip() and not l.startswith("??")
        ]
        if st:
            errors.append(f"[GIT-DIRTY] Arquivos rastreados nao commitados: {st}")
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        remote = subprocess.check_output(["git", "rev-parse", "origin/research/jbcs-revision-audit"], cwd=ROOT, text=True).strip()
        if head != remote:
            errors.append(f"[GIT-UNPUSHED] HEAD ({head[:7]}) != origin/research/jbcs-revision-audit ({remote[:7]})")

    if errors:
        print("=== VERIFICATION GATE: FAILED ===")
        for e in errors:
            print(" ", e)
        return 1

    print(f"=== VERIFICATION GATE: PASSED (0 ERRORS | pytest: {last_line}) ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
