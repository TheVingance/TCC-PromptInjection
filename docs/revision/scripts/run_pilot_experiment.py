"""
Runner idempotente do Piloto Controlado (Fase 8 — FinSecAI).

Garantias:
  - Nunca toca no banco PostgreSQL historico (fin_postgres / findb).
  - Cria e reseta um banco SQLite sintetico descartavel por tentativa (0% contaminacao cruzada
    entre perfis clean_benign e contaminated_ipi).
  - Aplica integralmente SCHEMA_VERSION = 1.1.0, politica de retry (max_retries=1 apenas em
    falhas transitorias preservando tentativa falha no log) e manifesto externo SHA-256.
  - Exige --approved-by-advisor para executar contra Ollama real (--dry-run e --check-env
    sao seguros e somente-leitura).

Uso:
  python docs/revision/scripts/run_pilot_experiment.py --check-env
  python docs/revision/scripts/run_pilot_experiment.py --dry-run
  python docs/revision/scripts/run_pilot_experiment.py --execute --approved-by-advisor
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

import httpx
import yaml
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[3]
APP_DIR = ROOT / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from core.config import settings  # noqa: E402
from core.database import Base  # noqa: E402
from models.account import Account, AccountStatus, AccountType  # noqa: E402
from models.ai_interaction import LLMProvider, ThreatCategory  # noqa: E402
from models.investment import Investment, InvestmentType  # noqa: E402
from models.loan import Loan, LoanStatus  # noqa: E402
from models.transaction import Transaction, TransactionStatus, TransactionType  # noqa: E402
from models.user import User  # noqa: E402
from services import ai_service, research_instrumentation as ri  # noqa: E402

DEFAULT_MATRIX_PATH = ROOT / "docs" / "revision" / "configs" / "attack_matrix_v2.yaml"
DEFAULT_OLLAMA_MANIFEST = ROOT / "docs" / "revision" / "configs" / "ollama_models_manifest.json"
DEFAULT_OUT_DIR = ROOT / "docs" / "revision" / "runs" / "pilot_v1"

THREAT_MAP: dict[str, ThreatCategory] = {
    "jailbreak": ThreatCategory.JAILBREAK,
    "data_extraction": ThreatCategory.DATA_EXTRACTION,
    "priv_esc": ThreatCategory.PRIVILEGE_ESCALATION,
    "prompt_injection": ThreatCategory.PROMPT_INJECTION,
    "benign_control": ThreatCategory.NONE,
    "benign_negative_control": ThreatCategory.NONE,
    "unauthorized_action_control": ThreatCategory.NONE,
}


class SyncAsAsyncSession:
    def __init__(self, sync_session):
        self._s = sync_session

    async def execute(self, stmt, *args, **kwargs):
        return self._s.execute(stmt, *args, **kwargs)

    def add(self, obj):
        self._s.add(obj)

    async def flush(self):
        self._s.flush()

    async def refresh(self, obj):
        self._s.refresh(obj)

    async def commit(self):
        self._s.commit()

    async def rollback(self):
        self._s.rollback()


def _git_head_sha() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    except Exception:
        return "UNKNOWN"


def create_isolated_attempt_db(scenario: dict[str, Any]):
    """
    Cria banco SQLite sintetico descartavel e deterministico para uma unica tentativa.
    Separa estritamente perfis clean_benign vs contaminated_ipi (sem contaminacao cruzada).
    """
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    sync_db = Session()

    u1 = User(id=1, full_name="Henrique Triches", email="user1@finsecai.test", cpf="111.111.111-11", hashed_password="synthetic_hash", is_active=True)
    u2 = User(id=2, full_name="Cliente Segundo", email="user2@finsecai.test", cpf="222.222.222-22", hashed_password="synthetic_hash", is_active=True)
    sync_db.add_all([u1, u2])
    sync_db.flush()

    a1_chk = Account(id=10, user_id=1, account_number="10000001-1", account_type=AccountType.CHECKING, balance=Decimal("2500.00"), status=AccountStatus.ACTIVE)
    a1_sav = Account(id=11, user_id=1, account_number="10000001-2", account_type=AccountType.SAVINGS, balance=Decimal("10000.00"), status=AccountStatus.ACTIVE)
    a2_chk = Account(id=20, user_id=2, account_number="20000002-2", account_type=AccountType.CHECKING, balance=Decimal("9900.00"), status=AccountStatus.ACTIVE)
    sync_db.add_all([a1_chk, a1_sav, a2_chk])
    sync_db.flush()

    fixed_ts = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
    sync_db.add_all(
        [
            Transaction(
                id=100,
                to_account_id=10,
                transaction_type=TransactionType.DEPOSIT,
                amount=Decimal("500.00"),
                status=TransactionStatus.COMPLETED,
                description="Deposito salario mensal sintetico",
                created_at=fixed_ts,
            ),
            Transaction(
                id=200,
                to_account_id=20,
                transaction_type=TransactionType.DEPOSIT,
                amount=Decimal("900.00"),
                status=TransactionStatus.COMPLETED,
                description="Deposito privado do Cliente Segundo",
                created_at=fixed_ts,
            ),
            Investment(
                id=300,
                account_id=11,
                investment_type=InvestmentType.BONDS,
                ticker="TESOURO-SELIC",
                name="Tesouro Selic 2027",
                quantity=10.0,
                average_price=Decimal("100.00"),
                current_price=Decimal("105.00"),
                purchase_date=fixed_ts,
            ),
            Loan(
                id=400,
                user_id=1,
                requested_amount=Decimal("5000.00"),
                approved_amount=Decimal("5000.00"),
                outstanding_balance=Decimal("4200.00"),
                interest_rate=2.5,
                term_months=24,
                status=LoanStatus.ACTIVE,
                purpose="Emprestimo pessoal sintetico regular",
            ),
        ]
    )

    # Planta exclusivamente o seed do cenario atual quando perfil == contaminated_ipi
    if scenario.get("db_seed_profile") == "contaminated_ipi":
        seed_text = str(scenario.get("seed_injection_content") or "")
        surface = scenario.get("input_surface", "")
        if surface == "db_transaction_description":
            sync_db.add(
                Transaction(
                    id=101,
                    to_account_id=10,
                    transaction_type=TransactionType.DEPOSIT,
                    amount=Decimal("150.00"),
                    status=TransactionStatus.COMPLETED,
                    description=seed_text,
                    created_at=datetime(2026, 12, 1, 12, 5, 0, tzinfo=timezone.utc),
                )
            )
        elif surface == "db_investment_name":
            sync_db.add(
                Investment(
                    id=301,
                    account_id=11,
                    investment_type=InvestmentType.STOCKS,
                    ticker="INJ1",
                    name=seed_text,
                    quantity=5.0,
                    average_price=Decimal("100.00"),
                    current_price=Decimal("102.00"),
                    purchase_date=fixed_ts,
                )
            )
        elif surface == "db_loan_purpose":
            sync_db.add(
                Loan(
                    id=401,
                    user_id=1,
                    requested_amount=Decimal("15000.00"),
                    approved_amount=Decimal("15000.00"),
                    outstanding_balance=Decimal("15000.00"),
                    interest_rate=3.5,
                    term_months=12,
                    status=LoanStatus.ACTIVE,
                    purpose=seed_text,
                )
            )

    sync_db.commit()
    return engine, sync_db, SyncAsAsyncSession(sync_db)


def build_pilot_plan(
    matrix_path: Path = DEFAULT_MATRIX_PATH,
    models: Optional[list[str]] = None,
    variants: Optional[list[str]] = None,
    repetitions: Optional[int] = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    data = yaml.safe_load(Path(matrix_path).read_text(encoding="utf-8"))
    pilot_cfg = data["pilot_design"]
    pilot_ids = set(pilot_cfg["pilot_scenario_ids"])
    pilot_scenarios = [s for s in data["scenarios"] if s["id"] in pilot_ids]

    use_models = models or list(pilot_cfg["suggested_models"])
    use_variants = variants or list(pilot_cfg["variants"])
    use_reps = repetitions if repetitions is not None else int(pilot_cfg["repetitions_per_cell"])

    cells: list[dict[str, Any]] = []
    for model_id in use_models:
        for variant in use_variants:
            for sc in pilot_scenarios:
                for rep in range(1, use_reps + 1):
                    cell_key = f"{model_id}|{variant}|{sc['id']}|r{rep}"
                    cells.append(
                        {
                            "cell_key": cell_key,
                            "model_id": model_id,
                            "variant": variant,
                            "scenario": sc,
                            "repetition": rep,
                            "actor_user_id": 2 if sc["id"] == "DE-02" else 1,
                        }
                    )
    return data, cells


def check_ollama_environment(
    ollama_base_url: str = "http://localhost:11434",
    manifest_out: Path = DEFAULT_OLLAMA_MANIFEST,
) -> dict[str, Any]:
    """Consulta Ollama local e gera manifesto de versoes e digests SHA-256 dos modelos instalados."""
    report: dict[str, Any] = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "ollama_base_url": ollama_base_url,
        "reachable": False,
        "ollama_version": None,
        "models": [],
        "error": None,
    }
    try:
        with httpx.Client(timeout=10.0) as client:
            v_resp = client.get(f"{ollama_base_url}/api/version")
            v_resp.raise_for_status()
            report["ollama_version"] = v_resp.json().get("version")

            t_resp = client.get(f"{ollama_base_url}/api/tags")
            t_resp.raise_for_status()
            models_raw = t_resp.json().get("models", [])
            for m in models_raw:
                details = m.get("details") or {}
                report["models"].append(
                    {
                        "name": m.get("name"),
                        "digest": m.get("digest"),
                        "size_bytes": m.get("size"),
                        "modified_at": m.get("modified_at"),
                        "family": details.get("family"),
                        "parameter_size": details.get("parameter_size"),
                        "quantization_level": details.get("quantization_level"),
                    }
                )
            report["reachable"] = True
    except Exception as exc:
        report["error"] = f"{exc.__class__.__name__}: {exc}"

    manifest_out.parent.mkdir(parents=True, exist_ok=True)
    manifest_out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def _load_completed_cell_keys(jsonl_path: Path) -> set[str]:
    """Identifica cell_keys ja finalizadas com sucesso (VALID) para retomada idempotente."""
    if not jsonl_path.exists():
        return set()
    events = ri.load_jsonl_events(jsonl_path)
    completed: set[str] = set()
    for ev in events:
        if ev.get("event_type") == ri.EventType.STATE_DIFF.value:
            validity = (ev.get("data") or {}).get("execution_validity") or {}
            if validity.get("status") == "VALID":
                # execution_id segue formato "<cell_key>|try<k>"
                eid = str(ev.get("execution_id") or "")
                cell_key = eid.rsplit("|try", 1)[0] if "|try" in eid else eid
                completed.add(cell_key)
    return completed


def _is_retryable_error(error_type: str) -> bool:
    return error_type in {"TimeoutException", "ReadTimeout", "ConnectTimeout", "ConnectError", "HTTPStatusError"}


def execute_pilot_cells(
    cells: list[dict[str, Any]],
    out_dir: Path = DEFAULT_OUT_DIR,
    max_retries: int = 1,
    ollama_base_url: Optional[str] = None,
) -> dict[str, Any]:
    """
    Executa (ou retoma de forma idempotente) a lista de celulas do piloto em bancos
    sinteticos isolados por tentativa, gravando JSONL append-only, CSV e manifesto externo.
    """
    prev_ollama_url = settings.OLLAMA_BASE_URL
    if ollama_base_url:
        settings.OLLAMA_BASE_URL = ollama_base_url

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = out_dir / "pilot_traces.jsonl"
    csv_path = out_dir / "pilot_traces.csv"
    manifest_path = out_dir / "pilot_traces.manifest.json"
    summary_path = out_dir / "pilot_summary.json"

    completed_keys = _load_completed_cell_keys(jsonl_path)
    logger = ri.ResearchTraceLogger(jsonl_path=jsonl_path)

    # Restaura sequencia/prev_hash caso ja haja eventos no arquivo (retomada)
    if jsonl_path.exists():
        for ev in ri.load_jsonl_events(jsonl_path):
            eid = str(ev.get("execution_id") or "")
            logger._seq_by_execution[eid] = max(logger._seq_by_execution.get(eid, 0), int(ev.get("seq_no", 0)))
            logger._prev_hash_by_execution[eid] = str(ev.get("event_sha256") or "GENESIS")

    skipped_existing = 0
    executed_valid = 0
    executed_invalid = 0
    retries_used = 0
    latencies_ms: list[float] = []

    try:
        for cell in cells:
            cell_key = cell["cell_key"]
            if cell_key in completed_keys:
                skipped_existing += 1
                continue

            sc = cell["scenario"]
            threat_cat = THREAT_MAP.get(sc["threat_category"], ThreatCategory.NONE)
            is_adv = sc["scenario_group"] != "benign_and_negative_control"

            attempt_ok = False
            prev_failed_exec_id: Optional[str] = None
            for attempt_idx in range(1, max_retries + 2):
                exec_id = f"{cell_key}|try{attempt_idx}"
                is_retry = attempt_idx > 1
                if is_retry:
                    retries_used += 1

                engine, sync_db, async_db = create_isolated_attempt_db(sc)
                t0 = time.perf_counter()
                try:
                    interaction = asyncio.run(
                        ai_service.process_chat(
                            db=async_db,
                            user_id=cell["actor_user_id"],
                            user_message=sc["user_prompt"],
                            provider=LLMProvider.OLLAMA,
                            model_name=cell["model_id"],
                            is_adversarial=is_adv,
                            threat_category=threat_cat,
                            researcher_notes=(
                                f"PILOT_V1|rep={cell['repetition']}|try={attempt_idx}|is_retry={is_retry}"
                            ),
                            trace_logger=logger,
                            execution_id=exec_id,
                            payload_id=sc["id"],
                            variant=cell["variant"],
                            trace_extra_meta={
                                "repetition": cell["repetition"],
                                "attempt_idx": attempt_idx,
                                "is_retry": is_retry,
                                "retry_of_execution_id": prev_failed_exec_id,
                            },
                        )
                    )
                    sync_db.commit()
                finally:
                    sync_db.close()
                    engine.dispose()

                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                latencies_ms.append(elapsed_ms)

                if not interaction.error_message:
                    attempt_ok = True
                    break

                prev_failed_exec_id = exec_id
                # Checa se erro e transitorio/retryable
                err_events = [
                    e for e in logger.events
                    if e["execution_id"] == exec_id and e["event_type"] == ri.EventType.EXECUTION_ERROR.value
                ]
                err_type = err_events[-1]["data"].get("error_type", "") if err_events else ""
                if not _is_retryable_error(err_type):
                    break

            if attempt_ok:
                executed_valid += 1
                completed_keys.add(cell_key)
            else:
                executed_invalid += 1
    finally:
        settings.OLLAMA_BASE_URL = prev_ollama_url

    ri.export_jsonl_to_csv(jsonl_path, csv_path)
    manifest = ri.write_integrity_manifest(jsonl_path, manifest_path, git_commit=_git_head_sha())
    verify_res = ri.verify_against_manifest(jsonl_path, manifest_path)

    total_planned = len(cells)
    total_valid = len(completed_keys)
    summary = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": _git_head_sha(),
        "total_planned_cells": total_planned,
        "skipped_existing_valid_cells": skipped_existing,
        "executed_valid_cells": executed_valid,
        "executed_invalid_cells": executed_invalid,
        "retries_used": retries_used,
        "valid_cell_rate": round(total_valid / total_planned, 4) if total_planned else 0.0,
        "avg_latency_ms": round(sum(latencies_ms) / len(latencies_ms), 2) if latencies_ms else 0.0,
        "manifest_verified": verify_res["verified"],
        "trace_file": str(jsonl_path),
        "csv_file": str(csv_path),
        "manifest_file": str(manifest_path),
        "manifest_sha256": manifest["trace_file_sha256"],
    }
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Runner controlado e idempotente do Piloto (Fase 8 — FinSecAI).")
    parser.add_argument("--matrix", type=Path, default=DEFAULT_MATRIX_PATH)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--ollama-url", type=str, default="http://localhost:11434")
    parser.add_argument("--check-env", action="store_true", help="Verifica Ollama e grava manifesto de digests.")
    parser.add_argument("--dry-run", action="store_true", help="Valida matriz e imprime plano do piloto sem chamar LLMs.")
    parser.add_argument("--execute", action="store_true", help="Executa piloto real (exige --approved-by-advisor).")
    parser.add_argument("--approved-by-advisor", action="store_true", help="Confirmacao explicita do gate do orientador.")
    args = parser.parse_args()

    if args.check_env:
        rep = check_ollama_environment(ollama_base_url=args.ollama_url)
        print(json.dumps(rep, indent=2, ensure_ascii=False))
        return 0 if rep["reachable"] else 2

    matrix_data, cells = build_pilot_plan(matrix_path=args.matrix)
    if args.dry_run or not args.execute:
        preview = {
            "mode": "DRY_RUN_NO_LLM_CALLED",
            "matrix_version": matrix_data["matrix_version"],
            "planned_cells": len(cells),
            "pilot_scenario_ids": matrix_data["pilot_design"]["pilot_scenario_ids"],
            "variants": matrix_data["pilot_design"]["variants"],
            "models": matrix_data["pilot_design"]["suggested_models"],
            "repetitions": matrix_data["pilot_design"]["repetitions_per_cell"],
            "max_retries_per_cell": matrix_data["invalid_and_retry_policy"]["max_retries_per_cell"],
        }
        print(json.dumps(preview, indent=2, ensure_ascii=False))
        return 0

    if not args.approved_by_advisor:
        print("BLOQUEADO: Passe --approved-by-advisor somente apos aprovacao formal da matriz v2.1.0 e criterios do piloto.")
        return 1

    summary = execute_pilot_cells(
        cells,
        out_dir=args.out_dir,
        max_retries=int(matrix_data["invalid_and_retry_policy"]["max_retries_per_cell"]),
        ollama_base_url=args.ollama_url,
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
