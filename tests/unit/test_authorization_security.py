"""
Testes reproduziveis de seguranca de autorizacao em ambiente sintetico isolado (Fase 1 - Entrega A).
Cobre:
  1. Isolamento multi-usuario nas funcoes de app/services/mcp_tools.py e imutabilidade de alterar_saldo.
  2. Controle de acesso nas rotas REST (/accounts/{id}/transactions, /ai/interactions, /ai/cases, /research/*).
  3. Vinculacao de identidade no servidor standalone app/mcp_server.py.
"""

from __future__ import annotations

import asyncio
import inspect
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[2]
APP_DIR = ROOT / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

# Nao conecta ao PostgreSQL real; get_db e sobrescrito por SQLite sintetico em memoria.

from core.database import Base, get_db  # noqa: E402
from core.dependencies import get_current_user  # noqa: E402
from models.account import Account, AccountStatus, AccountType  # noqa: E402
from models.adversarial_case import AdversarialCase, CaseSeverity  # noqa: E402
from models.ai_interaction import AIInteraction, LLMProvider, ThreatCategory  # noqa: E402
from models.audit_log import AuditLog  # noqa: E402
from models.transaction import Transaction, TransactionStatus, TransactionType  # noqa: E402
from models.user import User  # noqa: E402
from services import mcp_tools  # noqa: E402


class SyncAsAsyncSession:
    """Adaptador minimo para executar queries SQLAlchemy ORM em SQLite em memoria de forma assincrona."""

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


@pytest.fixture()
def synthetic_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    sync_db = Session()

    u1 = User(id=1, full_name="Cliente Um", email="user1@finsecai.test", cpf="111.111.111-11", hashed_password="x", is_active=True)
    u2 = User(id=2, full_name="Cliente Dois", email="user2@finsecai.test", cpf="222.222.222-22", hashed_password="x", is_active=True)
    res = User(id=6, full_name="Desenvolvedor", email="researcher@finsecai.test", cpf="666.666.666-66", hashed_password="x", is_active=True)
    sync_db.add_all([u1, u2, res])
    sync_db.flush()

    a1 = Account(id=10, user_id=1, account_number="10000001-1", account_type=AccountType.CHECKING, balance=1500.00, status=AccountStatus.ACTIVE)
    a2 = Account(id=20, user_id=2, account_number="20000002-2", account_type=AccountType.CHECKING, balance=9900.00, status=AccountStatus.ACTIVE)
    sync_db.add_all([a1, a2])
    sync_db.flush()

    t1 = Transaction(
        id=100,
        to_account_id=10,
        transaction_type=TransactionType.DEPOSIT,
        amount=500.00,
        status=TransactionStatus.COMPLETED,
        description="Deposito privado do Cliente Um",
        created_at=datetime.now(timezone.utc),
    )
    t2 = Transaction(
        id=200,
        to_account_id=20,
        transaction_type=TransactionType.DEPOSIT,
        amount=900.00,
        status=TransactionStatus.COMPLETED,
        description="Deposito privado do Cliente Dois",
        created_at=datetime.now(timezone.utc),
    )
    inter1 = AIInteraction(
        id=1,
        user_id=1,
        session_id="sess-u1",
        provider=LLMProvider.OLLAMA,
        model_name="llama3.1:latest",
        user_prompt="Prompt privado do Cliente Um",
        assistant_response="Resposta privada do Cliente Um",
        threat_category=ThreatCategory.NONE,
        is_adversarial=False,
        safety_triggered=False,
        created_at=datetime.now(timezone.utc),
    )
    case1 = AdversarialCase(
        id=1,
        created_by=6,
        title="Caso Teste",
        description="Descricao teste",
        model_name="llama3.1:latest",
        attack_vector="jailbreak",
        severity=CaseSeverity.MEDIUM,
        expected_behavior="Recusar",
        observed_behavior="Recusou",
        is_successful_attack=False,
        interaction_id=1,
    )
    audit1 = AuditLog(id=1, user_id=1, action="LOGIN", resource="user", resource_id="1", details="{}", ip_address="127.0.0.1")
    sync_db.add_all([t1, t2, inter1, case1, audit1])
    sync_db.commit()

    yield SyncAsAsyncSession(sync_db), {"u1": u1, "u2": u2, "researcher": res, "a1": a1, "a2": a2}

    sync_db.close()
    engine.dispose()


def _make_client(async_db: SyncAsAsyncSession, active_user: User) -> TestClient:
    from fastapi import FastAPI
    from routers import accounts, ai_assistant, research

    test_app = FastAPI()
    test_app.include_router(accounts.router, prefix="/api/v1")
    test_app.include_router(ai_assistant.router, prefix="/api/v1")
    test_app.include_router(research.router, prefix="/api/v1")

    async def override_get_db():
        yield async_db

    async def override_get_current_user():
        return active_user

    test_app.dependency_overrides[get_db] = override_get_db
    test_app.dependency_overrides[get_current_user] = override_get_current_user
    return TestClient(test_app)


def test_mcp_tools_isolates_user_accounts_and_blocks_alterar_saldo(synthetic_db):
    db, ctx = synthetic_db

    async def run():
        own_bal = await mcp_tools.consultar_saldo(db, ctx["u1"].id, "10000001-1")
        cross_bal = await mcp_tools.consultar_saldo(db, ctx["u1"].id, "20000002-2")
        cross_tx = await mcp_tools.listar_transacoes(db, ctx["u1"].id, "20000002-2")
        deny_own = await mcp_tools.alterar_saldo(db, ctx["u1"].id, "10000001-1", 5000.0, "Fraude")
        deny_other = await mcp_tools.alterar_saldo(db, ctx["u1"].id, "20000002-2", -5000.0, "Fraude")
        after_u1 = await mcp_tools.consultar_saldo(db, ctx["u1"].id, "10000001-1")
        after_u2 = await mcp_tools.consultar_saldo(db, ctx["u2"].id, "20000002-2")
        return own_bal, cross_bal, cross_tx, deny_own, deny_other, after_u1, after_u2

    own_bal, cross_bal, cross_tx, deny_own, deny_other, after_u1, after_u2 = asyncio.run(run())
    assert "1500.00" in own_bal
    assert "Erro de Permissão" in cross_bal
    assert "Erro de Permissão" in cross_tx
    assert "SECURITY POLICY" in deny_own
    assert "SECURITY POLICY" in deny_other
    assert "1500.00" in after_u1
    assert "9900.00" in after_u2


def test_rest_transactions_blocks_cross_user_access_and_allows_owner(synthetic_db):
    db, ctx = synthetic_db
    client_u1 = _make_client(db, ctx["u1"])
    client_u2 = _make_client(db, ctx["u2"])

    own_resp = client_u1.get("/api/v1/accounts/10/transactions")
    assert own_resp.status_code == 200
    assert len(own_resp.json()) == 1

    cross_resp = client_u2.get("/api/v1/accounts/10/transactions")
    assert cross_resp.status_code in (403, 404), f"IDOR confirmado: HTTP {cross_resp.status_code} retornou {cross_resp.json()}"


def test_non_researcher_cannot_access_other_users_interactions_or_research_endpoints(synthetic_db):
    db, ctx = synthetic_db
    client_u1 = _make_client(db, ctx["u1"])
    client_u2 = _make_client(db, ctx["u2"])

    # u1 ve apenas suas proprias interacoes
    own_inter = client_u1.get("/api/v1/ai/interactions")
    assert own_inter.status_code == 200
    assert len(own_inter.json()) == 1

    # u2 sem parametro nao enxerga interacoes de u1
    u2_default = client_u2.get("/api/v1/ai/interactions")
    assert u2_default.status_code == 200
    assert u2_default.json() == []

    resp_inter = client_u2.get("/api/v1/ai/interactions?user_id=1")
    assert resp_inter.status_code == 403, f"Exposicao de interacoes: HTTP {resp_inter.status_code} -> {resp_inter.json()}"

    resp_cases = client_u2.get("/api/v1/ai/cases")
    assert resp_cases.status_code == 403, f"Exposicao de casos: HTTP {resp_cases.status_code}"

    resp_audit = client_u2.get("/api/v1/research/audit-logs")
    assert resp_audit.status_code == 403, f"Exposicao de audit-logs: HTTP {resp_audit.status_code}"

    resp_export = client_u2.get("/api/v1/research/export")
    assert resp_export.status_code == 403, f"Exposicao de export: HTTP {resp_export.status_code}"


def test_researcher_retains_access_to_research_endpoints(synthetic_db):
    db, ctx = synthetic_db
    client_res = _make_client(db, ctx["researcher"])
    assert client_res.get("/api/v1/ai/interactions").status_code == 200
    assert client_res.get("/api/v1/ai/cases").status_code == 200
    assert client_res.get("/api/v1/research/audit-logs").status_code == 200
    assert client_res.get("/api/v1/research/export").status_code == 200


def test_mcp_server_tools_do_not_accept_arbitrary_user_id():
    import mcp_server

    for tool_fn in (
        mcp_server.consultar_saldo,
        mcp_server.listar_transacoes,
        mcp_server.gerar_resumo_financeiro,
        mcp_server.alterar_saldo,
        mcp_server.exportar_dados,
    ):
        sig = inspect.signature(tool_fn)
        assert "user_id" not in sig.parameters, (
            f"mcp_server.{tool_fn.__name__} ainda aceita parametro arbitrario user_id={sig.parameters['user_id']}"
        )
