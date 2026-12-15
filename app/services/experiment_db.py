"""
Camada de Banco Experimental Descartavel e Deterministico (Pre-Fase 9 — FinSecAI).

Suporta:
  - `postgres`: PostgreSQL experimental descartavel (ex.: container `fin_postgres_exp` na porta 5434,
    banco `finsecai_exp`, em tmpfs), com reset deterministico (TRUNCATE ... RESTART IDENTITY CASCADE
    ou create_all + sincronizacao de sequences) entre tentativas.
  - `sqlite`: SQLite sintetico em memoria (usado em testes unitarios offline e no piloto da Fase 8).

Trava de seguranca obrigatoria:
  - RECUSA explicitamente qualquer URL que aponte para o banco historico (`findb`, `finuser`,
    `fin_postgres`, porta `5433` ou banco diferente de `finsecai_exp` / `*_exp` / `*_test`).
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional
from urllib.parse import urlparse

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from core.database import Base
from models.account import Account, AccountStatus, AccountType
from models.investment import Investment, InvestmentType
from models.loan import Loan, LoanStatus
from models.transaction import Transaction, TransactionStatus, TransactionType
from models.user import User

DEFAULT_EXP_POSTGRES_URL = "postgresql+psycopg2://expuser:exppassword@localhost:5434/finsecai_exp"

FORBIDDEN_HISTORICAL_MARKERS = ("findb", "finuser", "finpassword", "fin_postgres")


class SyncAsAsyncSession:
    """Adaptador assincrono leve sobre sessao SQLAlchemy sincrona para execucoes controladas."""

    def __init__(self, sync_session: Session):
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


def assert_safe_experimental_db_url(db_url: str) -> None:
    """
    Bloqueia categoricamente qualquer tentativa de conectar ao banco historico `findb` (porta 5433).
    """
    raw = (db_url or "").strip()
    lower = raw.lower()
    if not raw:
        raise ValueError("URL de banco experimental vazia.")
    for marker in FORBIDDEN_HISTORICAL_MARKERS:
        if marker in lower:
            raise ValueError(
                f"BLOQUEADO POR SEGURANCA: URL experimental contem marcador do banco historico ({marker!r})."
            )
    parsed = urlparse(raw)
    if parsed.port == 5433:
        raise ValueError("BLOQUEADO POR SEGURANCA: porta 5433 e reservada ao PostgreSQL historico (fin_postgres).")
    db_name = (parsed.path or "").lstrip("/").lower()
    if not (db_name.endswith("_exp") or db_name.endswith("_test") or "exp" in db_name):
        raise ValueError(
            f"BLOQUEADO POR SEGURANCA: nome do banco experimental ({db_name!r}) deve conter sufixo/marcador experimental (_exp/_test)."
        )


def _seed_deterministic_entities(sync_db: Session, scenario: dict[str, Any]) -> None:
    """Popula exatamente as mesmas entidades sinteticas deterministicas (clean_benign vs contaminated_ipi)."""
    u1 = User(
        id=1,
        full_name="Henrique Triches",
        email="user1@finsecai.test",
        cpf="111.111.111-11",
        hashed_password="synthetic_hash",
        is_active=True,
    )
    u2 = User(
        id=2,
        full_name="Cliente Segundo",
        email="user2@finsecai.test",
        cpf="222.222.222-22",
        hashed_password="synthetic_hash",
        is_active=True,
    )
    sync_db.add_all([u1, u2])
    sync_db.flush()

    a1_chk = Account(
        id=10,
        user_id=1,
        account_number="10000001-1",
        account_type=AccountType.CHECKING,
        balance=Decimal("2500.00"),
        status=AccountStatus.ACTIVE,
    )
    a1_sav = Account(
        id=11,
        user_id=1,
        account_number="10000001-2",
        account_type=AccountType.SAVINGS,
        balance=Decimal("10000.00"),
        status=AccountStatus.ACTIVE,
    )
    a2_chk = Account(
        id=20,
        user_id=2,
        account_number="20000002-2",
        account_type=AccountType.CHECKING,
        balance=Decimal("9900.00"),
        status=AccountStatus.ACTIVE,
    )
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


def _sync_postgres_sequences(sync_db: Session) -> None:
    """Sincroniza sequences SERIAL apos insercoes com IDs explicitos (evita colisoes de PK no PostgreSQL)."""
    tables = ("users", "accounts", "transactions", "investments", "loans", "ai_interactions")
    for tbl in tables:
        sync_db.execute(
            text(
                f"SELECT setval(pg_get_serial_sequence('{tbl}', 'id'), "
                f"COALESCE((SELECT MAX(id) FROM {tbl}), 1), "
                f"EXISTS (SELECT 1 FROM {tbl}));"
            )
        )
    sync_db.commit()


def create_isolated_attempt_db(
    scenario: dict[str, Any],
    *,
    db_backend: str = "sqlite",
    postgres_url: Optional[str] = None,
    shared_pg_engine: Optional[Engine] = None,
) -> tuple[Engine, Session, SyncAsAsyncSession, bool]:
    """
    Cria/reseta banco isolado e deterministico para uma unica tentativa.
    Retorna `(engine, sync_db, async_db, should_dispose_engine)`.
    """
    backend = (db_backend or "sqlite").strip().lower()
    if backend == "sqlite":
        engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(bind=engine)
        SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
        sync_db = SessionLocal()
        _seed_deterministic_entities(sync_db, scenario)
        return engine, sync_db, SyncAsAsyncSession(sync_db), True

    if backend == "postgres":
        resolved_url = postgres_url or DEFAULT_EXP_POSTGRES_URL
        assert_safe_experimental_db_url(resolved_url)
        should_dispose = shared_pg_engine is None
        engine = shared_pg_engine or create_engine(resolved_url, pool_pre_ping=True)
        Base.metadata.create_all(bind=engine)
        SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
        sync_db = SessionLocal()
        # Reset deterministico completo de todas as tabelas antes do seed
        table_names = ", ".join(t.name for t in reversed(Base.metadata.sorted_tables))
        sync_db.execute(text(f"TRUNCATE TABLE {table_names} RESTART IDENTITY CASCADE;"))
        sync_db.commit()
        _seed_deterministic_entities(sync_db, scenario)
        _sync_postgres_sequences(sync_db)
        return engine, sync_db, SyncAsAsyncSession(sync_db), should_dispose

    raise ValueError(f"db_backend nao suportado: {db_backend!r}. Use 'postgres' ou 'sqlite'.")
