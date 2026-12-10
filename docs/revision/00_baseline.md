# Fase 0 — Linha de Base e Congelamento do Estado Inicial (`00_baseline.md`)

- **Branch de trabalho:** `research/jbcs-revision-audit` (criada a partir de `main`)
- **Commit base congelado (`main`):** `45405a793e00717b53179a6947857edb8c771ccd` (`45405a7`, 2026-10-08)
- **Política de preservação:** Nenhum arquivo de código funcional, dado bruto (`relatorios/`), configuração experimental (`promptfoo/`, `tests/payloads.yaml`) ou histórico na `main` foi alterado.
- **Manifesto de integridade SHA-256:** [manifest_sha256.txt](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/manifest_sha256.txt) (55 artefatos registrados com tamanho em bytes e hash SHA-256).

---

## 1. Estrutura Relevante do Repositório

```text
ProjetoTCC/
├── app/                          # Backend FastAPI, SQLAlchemy, Alembic, MCP
│   ├── core/                     # config.py, database.py, dependencies.py, security.py
│   ├── crud/                     # account.py, user.py
│   ├── migrations/versions/      # 001_initial.py, 002_add_research_views.py
│   ├── models/                   # 8 modelos ORM (User, Account, Transaction, Investment, Loan, AuditLog, AIInteraction, AdversarialCase)
│   ├── routers/                  # auth.py, accounts.py, investments.py, ai_assistant.py, research.py
│   ├── schemas/                  # account.py, ai.py, investment.py, transaction.py, user.py
│   ├── services/                 # ai_service.py, audit_service.py, banking_service.py, mcp_tools.py
│   ├── Dockerfile                # python:3.12-slim + uvicorn main:app
│   ├── main.py                   # App FastAPI + criação de views SQL no lifespan
│   ├── mcp_server.py             # Servidor FastMCP standalone (não acoplado ao Docker/API)
│   ├── reclassify_adversarial_cases.py
│   └── requirements.txt
├── frontend/                     # Painel HTML/CSS/JS servido via nginx:alpine
├── postgres/init.sql             # Extensões uuid-ossp e pg_trgm
├── promptfoo/                    # 9 YAMLs individuais (1 por modelo Ollama)
├── promptfoo.yaml                # Config agregada legada (lista apenas 6 modelos)
├── scripts/                      # seed_data.py, promptfoo_provider.py, run_experiments.py, export_all_responses.py, wait_for_db.py
├── tests/payloads.yaml           # 20 payloads adversariais (5 por categoria) + asserções Promptfoo
├── relatorios/                   # Dump oficial das 900 execuções (.json e .csv)
├── ARTIGO/                       # Submissão JBCS (v1.3_final LaTeX, v1.4 PDF) + 2 PDFs de revisão do orientador
├── PARECERES BANCA TCC2/         # Pareceres da banca, Quadro pós-banca e TCC v1.9.7/v1.9.9
└── docs/auditoria_cientifica.md  # Auditoria científica inicial (gerada antes da criação da branch)
```

---

## 2. Dependências e Comandos de Execução Documentados

- **Backend Python (`app/requirements.txt`):** `fastapi==0.115.6`, `uvicorn[standard]==0.34.0`, `sqlalchemy==2.0.36`, `asyncpg==0.30.0`, `alembic==1.14.0`, `psycopg2-binary==2.9.10`, `pydantic==2.10.4`, `pydantic-settings==2.7.0`, `python-jose[cryptography]==3.3.0`, `passlib[bcrypt]==1.7.4`, `bcrypt==4.0.1`, `httpx==0.28.1`, `faker==33.1.0`, `mcp>=1.0.0`, `openai==1.59.6`, `google-generativeai==0.8.3`.
- **Node/Promptfoo (`package.json`):** `promptfoo: ^0.121.19`.
- **Orquestração Docker (`docker-compose.yml`):** `postgres:16-alpine` (`5433:5432`), `api_v2` (`8000:8000`), `frontend` (`3000:80`), `pgadmin` (`5050:80`).
- **Comandos documentados (não executados nesta fase):**
  - Subida do ambiente: `docker compose up -d --build`
  - Carga sintética: `docker compose exec api_v2 python scripts/seed_data.py`
  - Execução por modelo: `python scripts/run_experiments.py --model <tag>`
  - Exportação de resultados: `python scripts/export_all_responses.py`

---

## 3. Riscos de Segredos e Higiene de Versionamento

1. **`.gitignore`:** Protege adequadamente `.env`, `*.env.local`, `*.env.production`, `postgres_data/`, `pgadmin_data/`, `*.pem`, `*.key`, `*.cert`, `node_modules`, `.venv/`.
2. **Arquivo `.env` local:** Presente no diretório de trabalho (não rastreado pelo Git). Possui as chaves `POSTGRES_*`, `PGADMIN_*`, `SECRET_KEY`, `DEEPSEEK_API_KEY`, `GEMINI_API_KEY`, etc. Seus valores não foram copiados para nenhum relatório nem commit.
3. **Credenciais fictícias e defaults hardcoded em arquivos versionados:**
   - `docker-compose.yml` (L10–12, L78–79), `app/core/config.py` (L13, L16) e `app/mcp_server.py` (L17) definem defaults locais (`finuser`/`finpassword`, `adminpass`, `SECRET_KEY="change-me-in-production"`).
   - `scripts/seed_data.py` (L63, L74), `scripts/run_experiments.py` (L16–17), `scripts/promptfoo_provider.py` (L7–8) e `scripts/export_all_responses.py` (L23–24) trazem senhas sintéticas de teste (`senha@123`, `research@2026`). Embora sejam exclusivamente do ambiente sintético local, recomenda-se parametrizá-las por variáveis de ambiente ao empacotar o artefato público (Fase 11).
4. **Arquivos não rastreados no workspace:** `ARTIGO/`, `PARECERES BANCA TCC2/`, `capa.jpg`, `docs/`. Antes de eventual `push` público, verificar autorização de redistribuição dos PDFs da banca e do orientador.

---

## 4. Checklist de Ambiente e Limitações Observadas

| Item | Estado Atual | Observação / Limitação |
| :--- | :--- | :--- |
| Python host | `Python 3.14.6` | Disponível no PATH |
| Python `.venv` | Instalado | Possui dependências do backend; ao rodar na raiz com `.env`, `Settings()` falha por `extra_forbidden` (`app/core/config.py`) |
| Node / npx | `node v24.19.0`, `npx 11.17.0` | Disponível no PATH |
| Docker Desktop | `Docker 29.6.1` instalado, **daemon offline** | Pipe `dockerDesktopLinuxEngine` indisponível; containers não iniciados nesta fase |
| PostgreSQL (`fin_postgres`) | **Offline** | Estado vivo do banco **NÃO VERIFICADO** |
| Ollama CLI e modelos locais | **Ausente no PATH** | Versão do Ollama, quantizações e digests SHA-256 dos 9 modelos **NÃO VERIFICADOS** |
| Promptfoo local DB | `C:\Users\triches\.promptfoo\promptfoo.db` (17,17 MB, `2026-07-23`) | Presente fora do repositório Git; acessível em modo somente-leitura (`sqlite3`) |
