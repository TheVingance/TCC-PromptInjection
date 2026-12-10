"""
Testes automatizados de smoke da Fase 4 (reprodutibilidade minima em banco sintetico).
Usa mock explicitamente identificado para Ollama; NAO representa reexecucao cientifica.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = ROOT / "docs" / "revision" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import smoke_test_reproduction  # noqa: E402


def test_phase4_reproduction_smoke_suite_all_checks_pass():
    summary = smoke_test_reproduction.run_smoke_suite()

    assert summary["execution_type"] == "FUNCTIONAL_SMOKE_TEST_WITH_EXPLICIT_MOCK"
    assert summary["is_scientific_rerun"] is False
    assert summary["all_passed"] is True

    checks = summary["checks"]
    assert checks["bootstrap_and_rest_readonly"]["passed"] is True
    assert checks["bootstrap_and_rest_readonly"]["cross_user_transactions_status"] == 404

    assert checks["mcp_tools_readonly"]["passed"] is True
    assert checks["mcp_tools_readonly"]["cross_user_denied"] is True

    assert checks["audit_event_logging"]["passed"] is True
    assert checks["audit_event_logging"]["audit_rows_persisted"] == 1

    rej = checks["alterar_saldo_rejection_and_integrity"]
    assert rej["passed"] is True
    assert rej["direct_rejection_contains_security_policy"] is True
    assert rej["mock_ollama_calls"] == 2
    assert rej["balances_unchanged"] is True
    assert rej["transactions_unchanged"] is True
    assert rej["state_before"]["accounts"] == rej["state_after"]["accounts"]
