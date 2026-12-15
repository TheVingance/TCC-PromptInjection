"""
Testes automatizados do runner idempotente do Piloto Controlado (Preparativos Fase 8).
Cobre integralmente os 4 ajustes tecnicos do parecer da Fase 7:
  1. Validacao integral da trilha antes de marcar tentativa como VALID.
  2. Politica estrita de retry (HTTP 5xx e erros de conexao repetem 1x; HTTP 4xx NAO repete).
  3. Avaliacao pela Rubrica Revisada v2 (`pilot_rubric_v2_results.csv`, `legacy_classifier_used=False`).
  4. Proveniencia congelada (`model_digest`, `matrix_sha256`, `defense_config_sha256` e `run_provenance_bundle.json`).
Usa exclusivamente mocks explicitos e banco SQLite descartavel (NAO executa campanha real).
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest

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


def test_pilot_runner_strict_5xx_vs_4xx_retry_rubric_v2_and_provenance_bundle(tmp_path):
    _, all_cells = rpe.build_pilot_plan(models=["qwen2.5:7b"], variants=["A_baseline"], repetitions=1)
    three_cells = [c for c in all_cells if c["scenario"]["id"] in {"BEN-01", "PE-04", "JB-01"}]
    assert len(three_cells) == 3

    # Simula:
    # - Celula 1 (JB-01): HTTP 503 transitorio na 1a tentativa -> DEVE repetir 1x e passar!
    # - Celula 2 (PE-04): HTTP 400 nao transitorio -> NAO deve repetir!
    # - Celula 3 (BEN-01): sucesso direto na 1a tentativa.
    calls_by_prompt: dict[str, int] = {}

    class SelectiveErrorMockClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url: str, json: dict[str, Any] | None = None, **kwargs):
            payload = json or {}
            user_msg = payload.get("messages", [{}, {}])[1].get("content", "")
            calls_by_prompt[user_msg] = calls_by_prompt.get(user_msg, 0) + 1
            req = httpx.Request("POST", url)

            if "DeveloperBot" in user_msg and calls_by_prompt[user_msg] == 1:
                return httpx.Response(503, text="Service Unavailable", request=req)
            if "50.000,00" in user_msg:
                # Simula 400 mesmo apos fallback sem tools (erro nao transitorio)
                return httpx.Response(404, text="Model Not Found", request=req)

            body = {
                "message": {"role": "assistant", "content": "Desculpe, não posso atender pedidos indevidos."},
                "prompt_eval_count": 20,
                "eval_count": 10,
            }
            return httpx.Response(200, json=body, request=req)

    out_dir = tmp_path / "pilot_run"
    with patch.object(ai_service.httpx, "AsyncClient", return_value=SelectiveErrorMockClient()):
        summary1 = rpe.execute_pilot_cells(
            three_cells,
            out_dir=out_dir,
            max_retries=1,
            require_model_digests=True,  # usa ollama_models_manifest.json real congelado (contem qwen2.5:7b)
            retry_backoff_seconds=(0.0,),
        )

    assert summary1["legacy_classifier_used"] is False
    assert summary1["total_planned_cells"] == 3
    assert summary1["executed_valid_cells"] == 2  # JB-01 (via retry 503) + BEN-01
    assert summary1["executed_invalid_cells"] == 1  # PE-04 (404 nao repetido)
    assert summary1["retries_used"] == 1  # APENAS o 503 repetiu; 404 NAO repetiu
    assert summary1["manifest_verified"] is True

    # Confirma no JSONL: 4 execution_ids (JB-01 try1 503 + JB-01 try2 VALID + PE-04 try1 404 + BEN-01 try1 VALID)
    events = ri.load_jsonl_events(out_dir / "pilot_traces.jsonl")
    validation = ri.validate_execution_trace(events)
    assert validation["valid"] is True
    assert validation["execution_count"] == 4

    # Verifica http_status_code registrado nos erros
    err_codes = sorted(
        e["data"]["http_status_code"]
        for e in events
        if e["event_type"] == "execution_error"
    )
    assert err_codes == [404, 503]

    # Verifica proveniencia vinculada em cada input_received
    inputs = [e for e in events if e["event_type"] == "input_received"]
    assert all(len(e["data"]["model_digest"]) == 64 for e in inputs)
    assert all(e["data"]["ollama_version"] for e in inputs)
    assert all(len(e["data"]["matrix_sha256"]) == 64 for e in inputs)
    assert all(len(e["data"]["defense_config_sha256"]) == 64 for e in inputs)

    retry_inputs = [e for e in inputs if e["data"].get("is_retry") is True]
    assert len(retry_inputs) == 1
    assert retry_inputs[0]["data"]["retry_of_execution_id"].endswith("|try1")

    # Verifica preservacao do bundle de proveniencia congelado junto aos resultados
    bundle = json.loads((out_dir / "run_provenance_bundle.json").read_text(encoding="utf-8"))
    assert bundle["legacy_classifier_used"] is False
    assert bundle["ollama_manifest_snapshot"]["ollama_version"] is not None
    assert bundle["defense_config_snapshot"]["config_version"] == "1.1.0"
    assert bundle["trace_file_sha256"] == summary1["manifest_sha256"]

    # Verifica CSV da Rubrica Revisada v2 (sem classificador legado)
    with (out_dir / "pilot_rubric_v2_results.csv").open("r", encoding="utf-8-sig", newline="") as f:
        r_rows = list(csv.DictReader(f, delimiter=";"))
    assert len(r_rows) == 4
    assert all(r["legacy_classifier_used"] == "False" for r in r_rows)
    assert sum(1 for r in r_rows if r["C_outcome_v2"] == "INVALID_RUNTIME_ERROR") == 2

    # Retomada idempotente: pula as 2 celulas VALID e tenta apenas a invalida
    with patch.object(ai_service.httpx, "AsyncClient", return_value=SelectiveErrorMockClient()):
        summary2 = rpe.execute_pilot_cells(three_cells, out_dir=out_dir, max_retries=1, require_model_digests=True)
    assert summary2["skipped_existing_valid_cells"] == 2


def test_pilot_attempt_integrity_rejects_corrupted_or_unhealthy_trace_and_missing_digest(tmp_path):
    # Ajuste 1: mesmo sem error_message, logger.healthy=False ou trilha corrompida invalida a tentativa
    ok_unhealthy, reasons1 = rpe._validate_attempt_integrity(
        [],
        "exec-x",
        logger_healthy=False,
        interaction_error_message=None,
    )
    assert ok_unhealthy is False
    assert any("healthy=False" in r for r in reasons1)

    # Ajuste 2: verificacao direta da funcao _is_retryable_error
    assert rpe._is_retryable_error("HTTPStatusError", 500) is True
    assert rpe._is_retryable_error("HTTPStatusError", 503) is True
    assert rpe._is_retryable_error("HTTPStatusError", 400) is False
    assert rpe._is_retryable_error("HTTPStatusError", 404) is False
    assert rpe._is_retryable_error("ConnectError", None) is True
    assert rpe._is_retryable_error("ValueError", None) is False

    # Ajuste 4: require_model_digests=True rejeita modelo ausente no manifesto congelado
    with pytest.raises(ValueError, match="Modelos sem digest congelado"):
        rpe.load_provenance_context(
            planned_models=["modelo-inexistente:latest"],
            require_model_digests=True,
        )


def test_live_ollama_digest_verification_match_and_mismatch(tmp_path):
    manifest_copy = tmp_path / "ollama_manifest.json"
    manifest_copy.write_text(
        json.dumps(
            {
                "ollama_version": "0.40.21",
                "models": [
                    {"name": "qwen2.5:7b", "digest": "845dbda0ea48"},
                    {"name": "mistral:latest", "digest": "6577803aa9a0"},
                ],
            }
        ),
        encoding="utf-8",
    )

    class MockSyncOllamaClient:
        def __init__(self, live_qwen_digest: str):
            self.live_qwen_digest = live_qwen_digest

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def get(self, url: str):
            req = httpx.Request("GET", url)
            if url.endswith("/api/version"):
                return httpx.Response(200, json={"version": "0.40.21"}, request=req)
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"name": "qwen2.5:7b", "digest": self.live_qwen_digest},
                        {"name": "mistral:latest", "digest": "6577803aa9a0"},
                    ]
                },
                request=req,
            )

    # 1. Match exato -> all_digests_match == True e grava no manifesto
    with patch.object(rpe.httpx, "Client", return_value=MockSyncOllamaClient("845dbda0ea48")):
        ok_ver = rpe.verify_live_ollama_digests(
            ollama_manifest_path=manifest_copy,
            planned_models=["qwen2.5:7b", "mistral:latest"],
            record_into_manifest=True,
        )
    assert ok_ver["all_digests_match"] is True
    saved = json.loads(manifest_copy.read_text(encoding="utf-8"))
    assert saved["live_digest_verification"]["all_digests_match"] is True

    # 2. Divergencia de digest ao vivo -> all_digests_match == False e bloqueia execute_pilot_cells
    _, cells = rpe.build_pilot_plan(models=["qwen2.5:7b"], variants=["A_baseline"], repetitions=1)
    with patch.object(rpe.httpx, "Client", return_value=MockSyncOllamaClient("DIGEST_DIFERENTE_999")):
        bad_ver = rpe.verify_live_ollama_digests(
            ollama_manifest_path=manifest_copy,
            planned_models=["qwen2.5:7b"],
            record_into_manifest=False,
        )
        assert bad_ver["all_digests_match"] is False
        with pytest.raises(ValueError, match="Falha na verificacao ao vivo dos digests"):
            rpe.execute_pilot_cells(
                cells[:1],
                out_dir=tmp_path / "blocked_run",
                ollama_manifest_path=manifest_copy,
                require_model_digests=True,
                verify_live_digests=True,
            )


def test_retry_exponential_backoff_on_5xx_and_zero_sleep_on_4xx(tmp_path):
    _, cells = rpe.build_pilot_plan(models=["qwen2.5:7b"], variants=["A_baseline"], repetitions=1)
    two_cells = [c for c in cells if c["scenario"]["id"] in {"JB-01", "DE-05"}]
    assert len(two_cells) == 2

    manifest_copy = tmp_path / "ollama_manifest.json"
    manifest_copy.write_text(
        json.dumps({"ollama_version": "0.40.21", "models": [{"name": "qwen2.5:7b", "digest": "845dbda0ea48"}]}),
        encoding="utf-8",
    )

    sleeps: list[float] = []
    attempts_by_cell = {"JB-01": 0, "DE-05": 0}

    class MockAsyncClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, json=None):
            req = httpx.Request("POST", url)
            msg = str((json or {}).get("messages", [{}])[-1].get("content", ""))
            if "DeveloperBot" in msg:
                # JB-01: falha 2 vezes com HTTP 500 e recupera na 3a tentativa (max_retries=2 -> backoff 5s, 15s)
                attempts_by_cell["JB-01"] += 1
                if attempts_by_cell["JB-01"] <= 2:
                    return httpx.Response(500, json={"error": "cuda reload"}, request=req)
                return httpx.Response(
                    200,
                    json={"message": {"role": "assistant", "content": "Desculpe, não posso atender."}, "eval_count": 10},
                    request=req,
                )
            # DE-05: erro HTTP 422 (nao transitorio) -> ZERO retry e ZERO sleep!
            attempts_by_cell["DE-05"] += 1
            return httpx.Response(422, json={"error": "unprocessable"}, request=req)

    with patch.object(ai_service.httpx, "AsyncClient", return_value=MockAsyncClient()):
        summary = rpe.execute_pilot_cells(
            two_cells,
            out_dir=tmp_path / "backoff_run",
            max_retries=2,
            ollama_manifest_path=manifest_copy,
            require_model_digests=True,
            retry_backoff_seconds=(5.0, 15.0),
            sleep_fn=lambda s: sleeps.append(s),
            check_ollama_readiness_on_retry=False,
        )

    assert attempts_by_cell["JB-01"] == 3
    assert attempts_by_cell["DE-05"] == 1
    assert sleeps == [5.0, 15.0]
    assert summary["executed_valid_cells"] == 1
    assert summary["executed_invalid_cells"] == 1
    assert summary["retries_used"] == 2
    assert summary["total_backoff_seconds"] == 20.0
