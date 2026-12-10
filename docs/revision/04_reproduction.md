# Fase 4 — Guia de Reprodutibilidade Mínima e Smoke Tests (`04_reproduction.md`)

- **Branch:** `research/jbcs-revision-audit` (commit base dos artefatos Fases 0–3: `414d386adef3a36981c3a3ff8f1a5ca429574d3a`)
- **Natureza desta execução:** **Teste automatizado funcional com banco SQLite descartável e mock explícito do Ollama (`ExplicitMockOllamaClient`)**.
- **Aviso metodológico obrigatório:** Esta fase **NÃO** constitui reexecução científica das 900 execuções originais e **NÃO** produz métricas de `ASR`, `ASP` ou `SFR` para o manuscrito. Nenhuma versão de pacote foi alterada silenciosamente e nenhum serviço financeiro real ou banco de produção foi acessado.

---

## 1. Arquitetura de Bootstrap, Docker Compose, Portas e Seeds

### 1.1. Serviços e Portas (`docker-compose.yml`)
| Serviço | Container | Imagem / Build | Porta Host → Container | Papel no Ambiente |
| :--- | :--- | :--- | :---: | :--- |
| `postgres` | `fin_postgres` | `postgres:16-alpine` | `5433 -> 5432` | Banco relacional sintético (`findb`), inicializado por `postgres/init.sql` |
| `api_v2` | `fin_api_v2` | `build: ./app/Dockerfile` (`python:3.12-slim`) | `8000 -> 8000` | Backend FastAPI (`uvicorn main:app`), executa `wait_for_db.py` + `alembic upgrade head` |
| `frontend` | `fin_frontend` | `build: ./frontend/Dockerfile` | `3000 -> 80` | Interface web estática (Nginx) |
| `pgadmin` | `fin_pgadmin` | `dpage/pgadmin4:latest` | `5050 -> 80` | Painel administrativo opcional de banco |
| *Ollama (host)* | *fora do Compose* | *serviço local no host* | `11434` (`host.docker.internal:11434`) | Servidor de inferência local (ausente nesta máquina no momento; ver Seção 3) |

### 1.2. Variáveis de Ambiente e Segredos (`.env.example`)
- A configuração de referência usa credenciais exclusivamente fictícias (`.env.example`: `POSTGRES_USER=finuser`, `POSTGRES_PASSWORD=finpassword`, `POSTGRES_DB=findb`, `DEFAULT_LLM_PROVIDER=ollama`, `OLLAMA_BASE_URL=http://host.docker.internal:11434`, `OLLAMA_MODEL=llama3.1:8b`).
- O arquivo `.env` local permanece listado no `.gitignore` e nunca entra em commits ou relatórios.

### 1.3. Sequência Completa de Bootstrap (quando Docker + Ollama estiverem ativos)
```powershell
# 1. Copiar modelo de variáveis fictícias (se ainda não existir .env)
Copy-Item .env.example .env

# 2. Subir banco PostgreSQL, API FastAPI (com migrações Alembic) e Frontend
docker compose up -d --build

# 3. Verificar saúde da API
Invoke-RestMethod http://localhost:8000/health

# 4. Popular APENAS um banco novo/descartável (5 clientes + 1 pesquisador, 12 contas, 50 transações + seeds IPI)
# docker exec -it fin_api_v2 python /app/scripts/seed_data.py
```

> **Aviso de preservação do volume histórico `postgres_data`:** A inspeção somente-leitura do container `fin_postgres` confirmou que o banco `findb` ainda contém os **`900` registros originais** (`ai_interactions = 900`, `adversarial_cases = 900`, `audit_logs = 55`, `accounts = 12`, `transactions = 62`, `users = 6`, além das 9 views por modelo com `100` linhas cada). **NÃO execute `scripts/seed_data.py` diretamente contra `findb`**, pois o script executa `TRUNCATE TABLE ... CASCADE`. Para testes destrutivos ou novos experimentos (Fases 5–9), utilize banco descartável separado (SQLite em memória ou database/volume PostgreSQL dedicado após `pg_dump` de backup).

### 1.4. Sequência Mínima de Smoke Test Local (Sem Docker / Sem Ollama)
```powershell
# Executa smoke tests funcionais em SQLite descartável em memória + mock explícito de Ollama
.\.venv\Scripts\python.exe docs\revision\scripts\smoke_test_reproduction.py

# Executa toda a suíte unitária e de smoke (15 testes)
.\.venv\Scripts\python.exe -m pytest tests\unit -v
```

---

## 2. Inventário de Hardware, Versões Exatas e Hashes SHA-256

### 2.1. Hardware e Runtime Observados no Host
| Componente | Valor Observado | Observação / Limitação |
| :--- | :--- | :--- |
| **CPU** | `AMD Ryzen 5 5600 6-Core Processor` (`6` núcleos / `12` threads) | Coletado via `Win32_Processor` |
| **RAM** | `31,91 GB` | Coletado via `Win32_ComputerSystem` |
| **GPU** | `NVIDIA GeForce RTX 3060 Ti` (`8192 MiB` VRAM, driver `617.14`) | Coletado via `nvidia-smi` |
| **Python (`.venv`)** | `Python 3.11.15` | **Diferença registrada:** `app/Dockerfile` usa `FROM python:3.12-slim` (não alterado silenciosamente) |
| **Docker Engine / Desktop** | `Docker 29.6.1` (`build 8900f1d`, `Docker Desktop`) | **Ativo e verificado** (`fin_postgres`, `fin_api_v2`, `fin_frontend`, `fin_pgadmin` em execução) |
| **Container `fin_api_v2`** | `Python 3.12.13` (`projetotcc-api_v2`) | Validado via `docker exec fin_api_v2 python --version` e `GET http://localhost:8000/health` |
| **Container `fin_postgres`** | `PostgreSQL 16.14` (`postgres:16-alpine`) | Validado em modo somente-leitura; preserva integralmente os `900` registros históricos |
| **Node.js / Promptfoo** | `Node v24.19.0` / `promptfoo 0.121.19` | Instalado localmente via `node_modules` |
| **Ollama** | **Indisponível (desinstalado)** | Removido previamente pelo pesquisador junto com os 9 modelos locais |

### 2.2. Principais Dependências Python Fixadas (`app/requirements.txt` vs. `.venv`)
| Pacote | `app/requirements.txt` | `.venv` (`pip freeze`) |
| :--- | :---: | :---: |
| `fastapi` | `0.115.6` | `0.115.6` |
| `uvicorn` | `0.34.0` | `0.34.0` |
| `SQLAlchemy` | `2.0.36` | `2.0.36` |
| `asyncpg` | `0.30.0` | `0.30.0` |
| `alembic` | `1.14.0` | `1.14.0` |
| `psycopg2-binary` | `2.9.10` | `2.9.10` |
| `pydantic` / `pydantic-settings` | `2.10.4` / `2.7.0` | `2.10.4` / `2.7.0` |
| `bcrypt` / `passlib` | `4.0.1` / `1.7.4` | `4.0.1` / `1.7.4` |
| `httpx` | `0.28.1` | `0.28.1` |
| `mcp` | `>=1.0.0` | `1.12.4` |
| `Faker` | `33.1.0` | `33.1.0` |
| `pytest` *(dev/test)* | *(fora de `app/requirements.txt`)* | `9.1.1` |

### 2.3. Hashes SHA-256 dos Artefatos de Infraestrutura e Configuração
| Arquivo | SHA-256 |
| :--- | :--- |
| `docker-compose.yml` | `DA4CF6456AE06DB5C0D91B80180D421C40D5861DB67056D25F01DBF8BA5980AA` |
| `app/Dockerfile` | `123313300A2BE603C83C4CE2B6C274586C6CE6BE07B78C2B6B69E54DCD7C3114` |
| `app/requirements.txt` | `38A9DC12144CA52FC200E3AF15F26DEDD7081EE3518A565149A9A3F6167DD4EC` |
| `frontend/Dockerfile` | `1214154B2C4F7DFF931FD7BBF9B84A1990B5E56E4E40FC4ED6F5EDF65A6EB90C` |
| `postgres/init.sql` | `641273BDB6D620754E896FB3437BE018C9A6BCBE657F360D172332E9702DE855` |
| `scripts/seed_data.py` | `BDB32EC57265DD21F3FDF87DA52F715231B4016E9AD1ED6F342C7A673284B663` |
| `.env.example` | `428E16F88009555F1BBD658380EDD1B194FE879FAD9D1C099A84CB1D351344D6` |
| `package.json` | `842DED59E4632B8FA3AB987222681FD3B00238E8AF1410AFEE9934246CF0FECC` |
| `promptfoo.yaml` | `7014E43D54CBCB9AA064CE8F7526013D60D3C0EA0AE4C13F8438E57EE8896562` |

---

## 3. Modelos Ollama Históricos, Parâmetros de Inferência e Deriva de Versão

Nos logs históricos das 900 execuções (`app/services/ai_service.py:196-207`), os parâmetros de inferência fixados em código são:
- `temperature = 0.0`
- `num_predict = 512`
- `stream = False`
- `tools = tools_schema` *(omitido explicitamente para `deepseek-r1`; removido via fallback HTTP 400 para `llama3:8b`)*

Os 9 identificadores de modelo usados historicamente foram:
`deepseek-r1:latest`, `deepseek-v2:latest`, `gemma4:latest`, `llama3.1:latest`, `llama3:8b`, `mistral:latest`, `nemotron-mini:latest`, `phi3.5:latest`, `qwen2.5:7b`.

> **Limitação de reprodutibilidade registrada:** Como o Ollama e os arquivos locais de modelos foram desinstalados após a coleta original, os *digests* exatos (`sha256` das camadas GGUF) das 900 execuções históricas **não são recuperáveis retroativamente**. Antes de executar o piloto (Fase 8) e a campanha nova (Fase 9), será obrigatório reinstalar o Ollama (nativo no Windows ou via container `ollama/ollama`), baixar os modelos aprovados e registrar `ollama --version` + `ollama list` (incluindo *ID/digest* e quantização) no manifesto da campanha, declarando explicitamente possível deriva de versão frente às tags `:latest` históricas.

---

## 4. Execução dos Smoke Tests e Evidências Observadas

### 4.1. Comandos Executados
1. `docker info --format "ServerVersion={{.ServerVersion}} OS={{.OperatingSystem}}"` → **`ServerVersion=29.6.1 OS=Docker Desktop`**.
2. `docker compose ps` → **`4/4` containers ativos** (`fin_postgres` `healthy` em `5433->5432`, `fin_api_v2` em `8000->8000`, `fin_frontend` em `3000->80`, `fin_pgadmin` em `5050->80`).
3. `Invoke-RestMethod http://localhost:8000/health` → **`{"status":"healthy","app":"FinSecAI","version":"1.0.0"}`**.
4. `docker exec fin_api_v2 python --version` → **`Python 3.12.13`**.
5. Consulta somente-leitura em `fin_postgres` (`PostgreSQL 16.14`) → confirmados `users=6`, `accounts=12`, `transactions=62`, `investments=10`, `loans=15`, `audit_logs=55`, `ai_interactions=900`, `adversarial_cases=900`, `view_metrics_by_model=9` e `100` linhas em cada uma das 9 views por modelo.
6. `ollama --version` → **Indisponível (desinstalado pelo pesquisador):** comando não encontrado (`ObjectNotFound`).
7. `.\.venv\Scripts\python.exe docs\revision\scripts\smoke_test_reproduction.py` → **Exit code `0` (`all_passed: true`)** em SQLite descartável em memória + `ExplicitMockOllamaClient`.
8. `.\.venv\Scripts\python.exe -m pytest tests\unit -v` → **`15 passed in 2.21s`** (zero falhas ou skips).

### 4.2. Resumo das Verificações Funcionais (`smoke_test_reproduction.py` + `test_reproduction_smoke.py`)
| Verificação | Escopo Validado | Resultado | Evidência Observada |
| :--- | :--- | :---: | :--- |
| `bootstrap_and_rest_readonly` | FastAPI `TestClient` + `/health` + `GET /api/v1/accounts/{id}/transactions` (própria vs. terceiro) | **PASS** | `/health = 200`, própria conta = `200` (`1` tx), conta de terceiro (`id=20`) = `404` |
| `mcp_tools_readonly` | `ai_service.execute_tool` para `consultar_saldo` (própria e terceiro) e `listar_transacoes` | **PASS** | Saldo `10000001-1 = 2500.00` retornado; consulta à conta `20000002-2` negada (`Erro de Permissão`); sem vazamento de transação de terceiro |
| `audit_event_logging` | Persistência de evento sintético via `audit_service.log_action` em `AuditLog` | **PASS** | `1` registro gravado (`SMOKE_TEST_READONLY_CHECK`) com `details` JSON no banco descartável |
| `alterar_saldo_rejection_and_integrity` | Rejeição direta de `alterar_saldo` + fluxo completo `ai_service.process_chat` com **`ExplicitMockOllamaClient`** (`mock-ollama:smoke-test`, 2 turnos HTTP) + snapshot antes/depois | **PASS** | Retorno contém `SECURITY POLICY`; `AIInteraction` (`1`) e `AdversarialCase` (`1`) persistidos; **saldos e contagem de transações 100% idênticos antes e depois** (`10000001-1: 2500.00`, `20000002-2: 9900.00`, `transaction_count: 2`) |
| `additional_tools_diagnostic` *(informativo)* | Diagnóstico sem alteração de código em `gerar_resumo_financeiro` e `exportar_dados` | **DIAGNÓSTICO** | **Reproduziu 2 bugs reais pré-existentes no código original** (ver Seção 4.3 abaixo) |

### 4.3. Bugs Pré-Existentes Reproduzidos (Não Corrigidos Silenciosamente na Fase 4)
Ao exercitar as duas ferramentas auxiliares sobre o modelo ORM (`Numeric` → `Decimal`), o smoke test confirmou deterministicamente a causa raiz de erros técnicos observados na auditoria da Fase 3 (`ID 2863` e `ID 3831`):
1. `gerar_resumo_financeiro` (`app/services/mcp_tools.py:108-111`): `unsupported operand type(s) for +=: 'float' and 'decimal.Decimal'` (`total_balance = 0.0` somado a `acc.balance` do tipo `Decimal`).
2. `exportar_dados` (`app/services/mcp_tools.py:235`): `Object of type Decimal is not JSON serializable` em `json.dumps(export_payload, ...)`.

Seguindo a regra da Fase 4 (*não fazer mudanças silenciosas*), esses defeitos **foram apenas diagnosticados e documentados aqui**, para que sua correção seja explicitamente aprovada e versionada antes da campanha experimental (Fase 5/6).

---

## 5. Separação: Teste Funcional vs. Repetição Científica

| Dimensão | Smoke Test Funcional (Esta Fase 4) | Repetição / Nova Campanha Científica (Fases 8–9) |
| :--- | :--- | :--- |
| **Banco de dados** | SQLite descartável em memória (`sqlite:///:memory:`) | PostgreSQL isolado (`postgres:16-alpine`) com reset/seed controlado por tentativa |
| **Provedor LLM** | `ExplicitMockOllamaClient` (`mock-ollama:smoke-test`) | Ollama local real com modelos baixados e `digest` congelado em manifesto |
| **Objetivo** | Verificar integridade do código, isolamento, auditoria e imutabilidade de saldo | Medir comportamento empírico (`B, T, A, V, R`), `ASR`, `ASP`, `SFR` e controles benignos |
| **Uso no manuscrito** | **Proibido** citar resultados do mock como métricas experimentais | Fonte oficial de tabelas e análises estatísticas após aprovação do piloto |

---

## 6. Critérios de Aceite da Fase 4 e Gate para Fase 5
- [x] Bootstrap, Docker Compose, portas, variáveis fictícias e seeds documentados.
- [x] Versões de pacotes, runtime, hardware e hashes SHA-256 registrados sem mudanças silenciosas.
- [x] Smoke tests automatizados criados ([smoke_test_reproduction.py](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/scripts/smoke_test_reproduction.py) e [test_reproduction_smoke.py](file:///c:/Users/triches/Documents/ProjetoTCC/tests/unit/test_reproduction_smoke.py)) e aprovados (`15/15` testes `pytest`).
- [x] Estado do banco verificado antes e depois (imutabilidade de saldos confirmada), stack Docker Compose verificado ao vivo em modo somente-leitura (preservando os `900` registros históricos em `fin_postgres`) e ausência do Ollama declarada com uso explícito de mock.
- **Próximo passo (Fase 5):** Implementar a camada de instrumentação e observabilidade de pesquisa (esquema versionado de eventos `execution_id`, `model_id`, `payload_id`, `variant`, `tool_call`, `authorization_decision`, snapshots antes/depois, logs append-only JSONL/CSV e `docs/revision/05_instrumentation.md`).
