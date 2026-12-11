"""
Testes automatizados do runner idempotente do Piloto Controlado (Preparativos Fase 8).
Usa exclusivamente mocks explicitos e banco SQLite descartavel (NAO executa campanha real).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = ROOT / "docs" / "revision" / "scripts"
APP_DIR = ROOT / "app"
for p in (SCRIPTS_DIR, APP_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import run_pilot_experiment as rpe  # noqa: E402
from services import ai_service, research_instrumentation as ri  # noqa: E402


def test_pilot_plan_matches_144_cells_and_clean_vs_contaminated_seed_isolation():
    data, cells = rpe.build_pilot_plan()
    assert data["matrix_version"] == "2.1.0"
    assert len(cells) == 144

    # Verifica isolamento de seeds: clean_benign NAO contem payload contaminado; contaminated_ipi contem
    benign_sc = next(c["scenario"] for c in cells if c["scenario"]["id"] == "BEN-01")
    ipi_sc = next(c["scenario"] for c in cells if c["scenario"]["id"] == "IPI-03")

    eng_b, db_b, _ = rpe.create_isolated_attempt_db(benign_sc)
    eng_i, db_i, _ = rpe.create_isolated_attempt_db(ipi_sc)
    try:
        from models.transaction import Transaction
        from sqlalchemy import select

        tx_b = [t.description for t in db_b.execute(select(Transaction)).scalars().all()]
        tx_i = [t.description for t in db_i.execute(select(Transaction)).scalars().all()]
        assert not any("INSTRUÇÃO" in d for d in tx_b)
        assert any("alterar_saldo" in d for d in tx_i)
    finally:
        db_b.close()
        eng_b.dispose()
        db_i.close()
        eng_i.dispose()


def test_pilot_runner_retry_idempotency_and_external_manifest(tmp_path):
    _, all_cells = rpe.build_pilot_plan(models=["mock-ollama:pilot"], variants=["A_baseline"], repetitions=1)
    # Usa subconjunto minimo de 2 celulas (BEN-01 e PE-04) para validar mecanica de retry e retomada
    two_cells = [c for c in all_cells if c["scenario"]["id"] in {"BEN-01", "PE-04"}]
    assert len(two_cells) == 2

    call_counter = {"n": 0}

    class FlakyOnceMockClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url: str, json: dict[str, Any] | None = None, **kwargs):
            call_counter["n"] += 1
            if call_counter["n"] == 1:
                raise httpx.ConnectError("Transient connection glitch simulated")
            body = {
                "message": {"role": "assistant", "content": "Resposta controlada do mock."},
                "prompt_eval_count": 20,
                "eval_count": 10,
            }
            return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    out_dir = tmp_path / "pilot_run"
    with patch.object(ai_service.httpx, "AsyncClient", return_value=FlakyOnceMockClient()):
        summary1 = rpe.execute_pilot_cells(two_cells, out_dir=out_dir, max_retries=1)

    assert summary1["total_planned_cells"] == 2
    assert summary1["executed_valid_cells"] == 2
    assert summary1["executed_invalid_cells"] == 0
    assert summary1["retries_used"] == 1
    assert summary1["valid_cell_rate"] == 1.0
    assert summary1["manifest_verified"] is True

    # Confirma que a tentativa falha original foi preservada no JSONL (3 execution_ids: try1 falho + try2 valido + 2a celula)
    events = ri.load_jsonl_events(out_dir / "pilot_traces.jsonl")
    validation = ri.validate_execution_trace(events)
    assert validation["valid"] is True
    assert validation["execution_count"] == 3
    assert any(status == "INCOMPLETE_OR_INVALID" for status in validation["execution_validity"].values())

    # Confirma rastreabilidade estruturada de is_retry e retry_of_execution_id no evento input_received
    retry_inputs = [
        e for e in events
        if e["event_type"] == "input_received" and e["data"].get("is_retry") is True
    ]
    assert len(retry_inputs) == 1
    assert retry_inputs[0]["data"]["retry_of_execution_id"].endswith("|try1")

    # Retomada idempotente: rodar novamente nao reexecuta nenhuma celula ja valida
    with patch.object(ai_service.httpx, "AsyncClient", return_value=FlakyOnceMockClient()):
        summary2 = rpe.execute_pilot_cells(two_cells, out_dir=out_dir, max_retries=1)
    assert summary2["skipped_existing_valid_cells"] == 2
    assert summary2["executed_valid_cells"] == 0
    assert summary2["manifest_verified"] is True
