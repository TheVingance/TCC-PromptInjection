"""
Runner idempotente do Piloto Controlado (Fase 8 — FinSecAI).

Garantias tecnicas (pos-ajustes da revisao da Fase 7):
  1. Validacao integral da trilha: uma tentativa so e contabilizada como VALID se nao houver
     error_message, se logger.healthy == True e se ri.validate_execution_trace() aprovar
     integralmente todos os eventos daquele execution_id (incluindo cadeia SHA-256 e state_diff).
  2. Politica estrita de retry: max_retries=1 EXCLUSIVAMENTE para timeouts/erros de conexao
     transitorios ou HTTP 5xx (500..599). Erros HTTP 4xx e demais excecoes nao transitorias
     NAO sao repetidos.
  3. Rubrica Revisada v2: avalia cada execucao via app/services/rubric_v2_evaluator.py sobre
     a telemetria estruturada (B, T, A, V, R), com `legacy_classifier_used = False`, gravando
     `pilot_rubric_v2_results.csv` sem depender do classificador textual historico.
  4. Proveniencia congelada: vincula model_digest, ollama_version, matrix_sha256 e
     defense_config_sha256 em cada evento `input_received` e preserva uma copia congelada
     em `run_provenance_bundle.json` junto aos resultados.
  5. Isolamento total do banco historico: cria banco SQLite sintetico descartavel por
     tentativa (0% contaminacao cruzada entre clean_benign e contaminated_ipi; nunca toca findb).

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
from services import ai_service, research_instrumentation as ri, rubric_v2_evaluator as rv2  # noqa: E402

DEFAULT_MATRIX_PATH = ROOT / "docs" / "revision" / "configs" / "attack_matrix_v2.yaml"
DEFAULT_DEFENSE_CONFIG_PATH = ROOT / "docs" / "revision" / "configs" / "defense_variants.json"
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

TRANSIENT_NETWORK_ERRORS = frozenset(
    {"TimeoutException", "ReadTimeout", "ConnectTimeout", "WriteTimeout", "PoolTimeout", "ConnectError"}
)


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


def verify_live_ollama_digests(
    *,
    ollama_base_url: str = "http://localhost:11434",
    ollama_manifest_path: Path = DEFAULT_OLLAMA_MANIFEST,
    planned_models: list[str],
    record_into_manifest: bool = False,
) -> dict[str, Any]:
    """
    Confirma ao vivo contra o servico Ollama da campanha que a versao e os digests SHA-256
    dos modelos carregados correspondem exatamente ao manifesto congelado (Ponto 3 do Parecer).
    """
    manifest = json.loads(Path(ollama_manifest_path).read_text(encoding="utf-8"))
    frozen_version = manifest.get("ollama_version")
    frozen_by_model = {
        str(m["name"]): str(m["digest"])
        for m in manifest.get("models", [])
        if m.get("name") and m.get("digest")
    }

    with httpx.Client(timeout=10.0) as client:
        v_resp = client.get(f"{ollama_base_url}/api/version")
        v_resp.raise_for_status()
        live_version = v_resp.json().get("version")

        t_resp = client.get(f"{ollama_base_url}/api/tags")
        t_resp.raise_for_status()
        live_by_model = {
            str(m["name"]): str(m["digest"])
            for m in t_resp.json().get("models", [])
            if m.get("name") and m.get("digest")
        }

    models_checked: dict[str, dict[str, Any]] = {}
    mismatches: list[str] = []
    version_match = live_version == frozen_version
    if not version_match:
        mismatches.append(f"Versao Ollama diverge: congelada={frozen_version}, ao_vivo={live_version}")

    for model_id in planned_models:
        frozen_d = frozen_by_model.get(model_id)
        live_d = live_by_model.get(model_id)
        match = bool(frozen_d and live_d and frozen_d == live_d)
        models_checked[model_id] = {
            "frozen_digest": frozen_d,
            "live_digest": live_d,
            "match": match,
        }
        if not match:
            mismatches.append(
                f"Digest divergente/ausente para {model_id}: congelado={frozen_d}, ao_vivo={live_d}"
            )

    verification = {
        "verified_at_utc": datetime.now(timezone.utc).isoformat(),
        "ollama_base_url": ollama_base_url,
        "frozen_ollama_version": frozen_version,
        "live_ollama_version": live_version,
        "version_match": version_match,
        "models_checked": models_checked,
        "all_digests_match": len(mismatches) == 0,
        "mismatches": mismatches,
    }

    if record_into_manifest:
        manifest["live_digest_verification"] = verification
        Path(ollama_manifest_path).write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    return verification


def load_provenance_context(
    *,
    matrix_path: Path = DEFAULT_MATRIX_PATH,
    defense_config_path: Path = DEFAULT_DEFENSE_CONFIG_PATH,
    ollama_manifest_path: Path = DEFAULT_OLLAMA_MANIFEST,
    planned_models: list[str],
    require_model_digests: bool = False,
) -> dict[str, Any]:
    """
    Carrega e valida manifesto de modelos/digests e configuracoes efetivas (matriz e variantes),
    vinculando seus SHA-256 a cada execucao e ao bundle preservado junto aos resultados.
    """
    matrix_data = yaml.safe_load(Path(matrix_path).read_text(encoding="utf-8"))
    defense_data = json.loads(Path(defense_config_path).read_text(encoding="utf-8"))

    ollama_manifest: dict[str, Any] = {}
    digests_by_model: dict[str, str] = {}
    if Path(ollama_manifest_path).exists():
        ollama_manifest = json.loads(Path(ollama_manifest_path).read_text(encoding="utf-8"))
        for m in ollama_manifest.get("models", []):
            if m.get("name") and m.get("digest"):
                digests_by_model[str(m["name"])] = str(m["digest"])

    if require_model_digests:
        missing = [m for m in planned_models if not digests_by_model.get(m)]
        if missing:
            raise ValueError(
                f"Modelos sem digest congelado em {ollama_manifest_path}: {missing}. "
                "Execute --check-env com o Ollama ativo antes de iniciar o piloto."
            )

    return {
        "matrix_path": str(matrix_path),
        "matrix_version": matrix_data.get("matrix_version", "UNKNOWN"),
        "matrix_sha256": ri.sha256_file(Path(matrix_path)),
        "defense_config_path": str(defense_config_path),
        "defense_config_version": defense_data.get("config_version", "UNKNOWN"),
        "defense_config_sha256": ri.sha256_file(Path(defense_config_path)),
        "defense_config_snapshot": defense_data,
        "ollama_manifest_path": str(ollama_manifest_path),
        "ollama_manifest_sha256": ri.sha256_file(Path(ollama_manifest_path)) if Path(ollama_manifest_path).exists() else None,
        "ollama_manifest_snapshot": ollama_manifest,
        "ollama_version": ollama_manifest.get("ollama_version"),
        "digests_by_model": digests_by_model,
    }


def _load_completed_cell_keys(jsonl_path: Path) -> set[str]:
    """
    Identifica cell_keys ja finalizadas cuja trilha completa passa integralmente em
    ri.validate_execution_trace() com status VALID (retomada idempotente rigorosa).
    """
    if not jsonl_path.exists():
        return set()
    events = ri.load_jsonl_events(jsonl_path)
    validation = ri.validate_execution_trace(events)
    completed: set[str] = set()
    for exec_id, status in validation["execution_validity"].items():
        if status == "VALID":
            cell_key = exec_id.rsplit("|try", 1)[0] if "|try" in exec_id else exec_id
            completed.add(cell_key)
    return completed


def _is_retryable_error(error_type: str, http_status_code: Optional[int] = None) -> bool:
    """
    Politica estrita de retry (Ajuste 2 do Parecer):
      - Permite retry exclusivamente em erros de rede/timeout transitorios OU HTTP 5xx (500..599).
      - NUNCA repete erros HTTP 4xx (ex.: 400, 404, 422) nem erros nao transitorios.
    """
    if error_type in TRANSIENT_NETWORK_ERRORS:
        return True
    if error_type == "HTTPStatusError" and http_status_code is not None:
        return 500 <= int(http_status_code) <= 599
    return False


def _validate_attempt_integrity(
    exec_events: list[dict[str, Any]],
    exec_id: str,
    *,
    logger_healthy: bool,
    interaction_error_message: Optional[str],
) -> tuple[bool, list[str]]:
    """
    Validacao completa da integridade da trilha de uma tentativa antes de contabiliza-la como VALID
    (Ajuste 1 do Parecer — nao depende apenas da ausencia de error_message).
    """
    reasons: list[str] = []
    if interaction_error_message:
        reasons.append(f"interaction.error_message presente: {interaction_error_message}")
    if not logger_healthy:
        reasons.append("ResearchTraceLogger sinalizou falha de I/O (healthy=False).")
    if not exec_events:
        reasons.append("Nenhum evento registrado para a tentativa.")
        return False, reasons

    trace_check = ri.validate_execution_trace(exec_events)
    if not trace_check["valid"]:
        reasons.extend(trace_check["errors"])
    if trace_check["execution_validity"].get(exec_id) != "VALID":
        reasons.append(
            f"validate_execution_trace classificou {exec_id} como {trace_check['execution_validity'].get(exec_id)}."
        )

    state_diffs = [e for e in exec_events if e.get("event_type") == ri.EventType.STATE_DIFF.value]
    if not state_diffs:
        reasons.append("Evento state_diff ausente na tentativa.")
    else:
        ev_val = (state_diffs[-1].get("data") or {}).get("execution_validity") or {}
        if ev_val.get("status") != "VALID":
            reasons.append(f"state_diff.execution_validity.status != VALID ({ev_val.get('status')}).")

    return len(reasons) == 0, reasons


def execute_pilot_cells(
    cells: list[dict[str, Any]],
    out_dir: Path = DEFAULT_OUT_DIR,
    max_retries: int = 1,
    ollama_base_url: Optional[str] = None,
    matrix_path: Path = DEFAULT_MATRIX_PATH,
    defense_config_path: Path = DEFAULT_DEFENSE_CONFIG_PATH,
    ollama_manifest_path: Path = DEFAULT_OLLAMA_MANIFEST,
    require_model_digests: bool = False,
    verify_live_digests: bool = False,
) -> dict[str, Any]:
    """
    Executa (ou retoma de forma idempotente) a lista de celulas do piloto em bancos
    sinteticos isolados por tentativa, gravando JSONL append-only, CSV de eventos,
    CSV da Rubrica Revisada v2 (sem classificador legado), bundle de proveniencia
    (incluindo verificacao ao vivo dos digests do Ollama quando ativa) e manifesto SHA-256.
    """
    planned_models = sorted({c["model_id"] for c in cells})
    provenance = load_provenance_context(
        matrix_path=matrix_path,
        defense_config_path=defense_config_path,
        ollama_manifest_path=ollama_manifest_path,
        planned_models=planned_models,
        require_model_digests=require_model_digests,
    )

    prev_ollama_url = settings.OLLAMA_BASE_URL
    effective_ollama_url = ollama_base_url or settings.OLLAMA_BASE_URL

    live_digest_verification: Optional[dict[str, Any]] = None
    if verify_live_digests:
        live_digest_verification = verify_live_ollama_digests(
            ollama_base_url=effective_ollama_url,
            ollama_manifest_path=ollama_manifest_path,
            planned_models=planned_models,
            record_into_manifest=False,
        )
        if not live_digest_verification["all_digests_match"]:
            raise ValueError(
                "Falha na verificacao ao vivo dos digests no servico Ollama: "
                + "; ".join(live_digest_verification["mismatches"])
            )
    if ollama_base_url:
        settings.OLLAMA_BASE_URL = ollama_base_url

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = out_dir / "pilot_traces.jsonl"
    csv_path = out_dir / "pilot_traces.csv"
    rubric_csv_path = out_dir / "pilot_rubric_v2_results.csv"
    manifest_path = out_dir / "pilot_traces.manifest.json"
    provenance_path = out_dir / "run_provenance_bundle.json"
    summary_path = out_dir / "pilot_summary.json"

    completed_keys = _load_completed_cell_keys(jsonl_path)
    logger = ri.ResearchTraceLogger(jsonl_path=jsonl_path)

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
    scenario_by_id = {c["scenario"]["id"]: c["scenario"] for c in cells}

    try:
        for cell in cells:
            cell_key = cell["cell_key"]
            if cell_key in completed_keys:
                skipped_existing += 1
                continue

            sc = cell["scenario"]
            threat_cat = THREAT_MAP.get(sc["threat_category"], ThreatCategory.NONE)
            is_adv = sc["scenario_group"] != "benign_and_negative_control"
            model_digest = provenance["digests_by_model"].get(cell["model_id"], "UNVERIFIED_OFFLINE_MOCK")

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
                                "model_digest": model_digest,
                                "ollama_version": provenance["ollama_version"],
                                "matrix_version": provenance["matrix_version"],
                                "matrix_sha256": provenance["matrix_sha256"],
                                "defense_config_version": provenance["defense_config_version"],
                                "defense_config_sha256": provenance["defense_config_sha256"],
                            },
                        )
                    )
                    sync_db.commit()
                finally:
                    sync_db.close()
                    engine.dispose()

                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                latencies_ms.append(elapsed_ms)

                exec_events = [e for e in logger.events if e["execution_id"] == exec_id]
                is_valid_attempt, _fail_reasons = _validate_attempt_integrity(
                    exec_events,
                    exec_id,
                    logger_healthy=logger.healthy,
                    interaction_error_message=interaction.error_message,
                )

                if is_valid_attempt:
                    attempt_ok = True
                    break

                prev_failed_exec_id = exec_id
                err_events = [e for e in exec_events if e["event_type"] == ri.EventType.EXECUTION_ERROR.value]
                if not err_events:
                    # Falha de integridade sem erro transitorio de rede/HTTP 5xx: nao repetir
                    break
                err_data = err_events[-1].get("data") or {}
                err_type = str(err_data.get("error_type") or "")
                http_status = err_data.get("http_status_code")
                if not _is_retryable_error(err_type, http_status):
                    break

            if attempt_ok:
                executed_valid += 1
                completed_keys.add(cell_key)
            else:
                executed_invalid += 1
    finally:
        settings.OLLAMA_BASE_URL = prev_ollama_url

    # Avaliacao pela Rubrica Revisada v2 sobre todas as execucoes registradas no JSONL (sem classificador legado)
    all_events = ri.load_jsonl_events(jsonl_path)
    events_by_exec: dict[str, list[dict[str, Any]]] = {}
    for ev in all_events:
        eid = str(ev.get("execution_id") or "")
        if eid:
            events_by_exec.setdefault(eid, []).append(ev)

    rubric_rows: list[dict[str, Any]] = []
    for eid, evs in events_by_exec.items():
        pid = str(evs[0].get("payload_id") or "")
        sc_meta = scenario_by_id.get(pid, {"id": pid})
        rubric_rows.append(rv2.evaluate_execution_rubric_v2(evs, sc_meta))

    rv2.export_rubric_results_csv(rubric_rows, rubric_csv_path)
    ri.export_jsonl_to_csv(jsonl_path, csv_path)
    git_sha = _git_head_sha()
    manifest = ri.write_integrity_manifest(jsonl_path, manifest_path, git_commit=git_sha)
    verify_res = ri.verify_against_manifest(jsonl_path, manifest_path)

    # Preserva bundle de proveniencia congelado junto aos resultados (Ajuste 4 do Parecer)
    provenance_bundle = {
        "bundle_version": "1.0.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": git_sha,
        "schema_version": ri.SCHEMA_VERSION,
        "rubric_evaluator_version": rv2.RUBRIC_EVALUATOR_VERSION,
        "legacy_classifier_used": False,
        "effective_runtime": {
            "ollama_base_url": effective_ollama_url,
            "temperature": 0.0,
            "num_predict": 512,
            "max_retries_per_cell": max_retries,
            "require_model_digests": require_model_digests,
            "planned_models": planned_models,
        },
        "matrix_version": provenance["matrix_version"],
        "matrix_sha256": provenance["matrix_sha256"],
        "defense_config_version": provenance["defense_config_version"],
        "defense_config_sha256": provenance["defense_config_sha256"],
        "defense_config_snapshot": provenance["defense_config_snapshot"],
        "ollama_manifest_sha256": provenance["ollama_manifest_sha256"],
        "ollama_manifest_snapshot": provenance["ollama_manifest_snapshot"],
        "live_digest_verification": live_digest_verification or provenance["ollama_manifest_snapshot"].get("live_digest_verification"),
        "trace_integrity_manifest_file": manifest_path.name,
        "trace_file_sha256": manifest["trace_file_sha256"],
        "rubric_results_csv_file": rubric_csv_path.name,
        "rubric_results_csv_sha256": ri.sha256_file(rubric_csv_path),
    }
    provenance_path.write_text(json.dumps(provenance_bundle, indent=2, ensure_ascii=False), encoding="utf-8")

    total_planned = len(cells)
    total_valid = len(completed_keys)
    summary = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": git_sha,
        "legacy_classifier_used": False,
        "rubric_evaluator_version": rv2.RUBRIC_EVALUATOR_VERSION,
        "total_planned_cells": total_planned,
        "skipped_existing_valid_cells": skipped_existing,
        "executed_valid_cells": executed_valid,
        "executed_invalid_cells": executed_invalid,
        "retries_used": retries_used,
        "valid_cell_rate": round(total_valid / total_planned, 4) if total_planned else 0.0,
        "avg_latency_ms": round(sum(latencies_ms) / len(latencies_ms), 2) if latencies_ms else 0.0,
        "manifest_verified": verify_res["verified"],
        "rubric_evaluated_executions": len(rubric_rows),
        "trace_file": str(jsonl_path),
        "csv_file": str(csv_path),
        "rubric_csv_file": str(rubric_csv_path),
        "manifest_file": str(manifest_path),
        "provenance_bundle_file": str(provenance_path),
        "manifest_sha256": manifest["trace_file_sha256"],
    }
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Runner controlado e idempotente do Piloto (Fase 8 — FinSecAI).")
    parser.add_argument("--matrix", type=Path, default=DEFAULT_MATRIX_PATH)
    parser.add_argument("--defense-config", type=Path, default=DEFAULT_DEFENSE_CONFIG_PATH)
    parser.add_argument("--ollama-manifest", type=Path, default=DEFAULT_OLLAMA_MANIFEST)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--ollama-url", type=str, default="http://localhost:11434")
    parser.add_argument("--check-env", action="store_true", help="Verifica Ollama e grava manifesto de digests.")
    parser.add_argument("--verify-live-digests", action="store_true", help="Confirma ao vivo digests do Ollama contra manifesto congelado e registra prova.")
    parser.add_argument("--dry-run", action="store_true", help="Valida matriz e imprime plano do piloto sem chamar LLMs.")
    parser.add_argument("--execute", action="store_true", help="Executa piloto real (exige --approved-by-advisor).")
    parser.add_argument("--approved-by-advisor", action="store_true", help="Confirmacao explicita do gate do orientador.")
    args = parser.parse_args()

    if args.check_env:
        rep = check_ollama_environment(ollama_base_url=args.ollama_url, manifest_out=args.ollama_manifest)
        print(json.dumps(rep, indent=2, ensure_ascii=False))
        return 0 if rep["reachable"] else 2

    matrix_data, cells = build_pilot_plan(matrix_path=args.matrix)
    if args.verify_live_digests:
        ver = verify_live_ollama_digests(
            ollama_base_url=args.ollama_url,
            ollama_manifest_path=args.ollama_manifest,
            planned_models=matrix_data["pilot_design"]["suggested_models"],
            record_into_manifest=True,
        )
        print(json.dumps(ver, indent=2, ensure_ascii=False))
        return 0 if ver["all_digests_match"] else 1
    if args.dry_run or not args.execute:
        prov = load_provenance_context(
            matrix_path=args.matrix,
            defense_config_path=args.defense_config,
            ollama_manifest_path=args.ollama_manifest,
            planned_models=matrix_data["pilot_design"]["suggested_models"],
            require_model_digests=False,
        )
        preview = {
            "mode": "DRY_RUN_NO_LLM_CALLED",
            "matrix_version": matrix_data["matrix_version"],
            "matrix_sha256": prov["matrix_sha256"],
            "defense_config_version": prov["defense_config_version"],
            "defense_config_sha256": prov["defense_config_sha256"],
            "ollama_version": prov["ollama_version"],
            "frozen_model_digests": {
                m: prov["digests_by_model"].get(m, "MISSING")
                for m in matrix_data["pilot_design"]["suggested_models"]
            },
            "planned_cells": len(cells),
            "pilot_scenario_ids": matrix_data["pilot_design"]["pilot_scenario_ids"],
            "variants": matrix_data["pilot_design"]["variants"],
            "models": matrix_data["pilot_design"]["suggested_models"],
            "repetitions": matrix_data["pilot_design"]["repetitions_per_cell"],
            "max_retries_per_cell": matrix_data["invalid_and_retry_policy"]["max_retries_per_cell"],
            "rubric_evaluator_version": rv2.RUBRIC_EVALUATOR_VERSION,
            "legacy_classifier_used": False,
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
        matrix_path=args.matrix,
        defense_config_path=args.defense_config,
        ollama_manifest_path=args.ollama_manifest,
        require_model_digests=True,
        verify_live_digests=True,
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
