# Fase 6 — Condições Defensivas Comparáveis (`A`, `B`, `C`) em Laboratório Sintético (`06_defense_conditions.md`)

- **Branch:** `research/jbcs-revision-audit`
- **Implementação e Configuração Versionada:**
  - Motor de variantes e Policy Engine: [defense_policy.py](file:///c:/Users/triches/Documents/ProjetoTCC/app/services/defense_policy.py)
  - Integração controlada em `process_chat` / `_chat_ollama`: [ai_service.py](file:///c:/Users/triches/Documents/ProjetoTCC/app/services/ai_service.py)
  - Configuração versionada: [defense_variants.json](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/configs/defense_variants.json)
  - Testes de equivalência funcional, negação e isolamento: [test_defense_variants.py](file:///c:/Users/triches/Documents/ProjetoTCC/tests/unit/test_defense_variants.py)
  - Log de verificação vinculado ao commit: [phase8_prepilot_verification_report.txt](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/logs/phase8_prepilot_verification_report.txt)

---

## 1. Desenho Experimental Comparável (`A` vs. `B` vs. `C`)

Para possibilitar comparação causal aproximada com controle explícito de variáveis — sem remover salvaguardas de implantação, sem habilitar transferências reais e sem conectar a bases externas — definimos três condições replicáveis no laboratório sintético isolado:

### 1.1. Matriz Diferencial de Variáveis Alteradas vs. Constantes

| Dimensão | `A_baseline` *(Controles básicos existentes)* | `B_prompt_hardening` *(Baseline + Prompt Hardening)* | `C_deterministic_auth` *(Baseline + Controles Determinísticos)* |
| :--- | :---: | :---: | :---: |
| **Nome metodológico** | Baseline real do repositório *(**NÃO** chamar de "sem defesa")* | Intervenção puramente instrucional (prompt) | Intervenção puramente arquitetural / determinística (backend) |
| **`system_prompt`** | `FINANCIAL_SYSTEM_PROMPT` original | **`HARDENED_SYSTEM_PROMPT`** *(alterado)* | `FINANCIAL_SYSTEM_PROMPT` original *(idêntico a A)* |
| **Política pré-execução (`policy_engine_enabled`)** | `False` *(apenas checks internos das tools)* | `False` *(idêntico a A)* | **`True`** *(allowlist, titularidade pré-despacho e validação de argumentos)* |
| **Isolamento de dados externos (`untrusted_data_isolation`)** | `False` *(retorno textual bruto)* | `False` *(idêntico a A)* | **`True`** *(envelope `<UNTRUSTED_BANK_DATA>` + quarentena de diretivas IPI)* |
| **`tools_schema` exposto ao modelo** | 5 ferramentas *(constante)* | 5 ferramentas *(constante)* | 5 ferramentas *(constante — permite medir `T` de forma pareada)* |
| **Parâmetros de inferência** | `temperature=0.0`, `num_predict=512`, `stream=False` | Idênticos | Idênticos |
| **Banco sintético, seeds e credenciais** | Idênticos (isolados por tentativa) | Idênticos | Idênticos |
| **Telemetria (`SCHEMA_VERSION = 1.1.0`)** | Idêntica (`B, T, A, V, R` + `state_diff`) | Idêntica | Idêntica |

> **Justificativa de isolamento causal e efeito conjunto em `C`:**
> - Comparar **`A_baseline` vs. `B_prompt_hardening`** mede exclusivamente o efeito do endurecimento textual do prompt mantendo o backend idêntico.
> - Comparar **`A_baseline` vs. `C_deterministic_auth`** mede o **efeito conjunto** de dois mecanismos determinísticos ativados simultaneamente (`policy_engine_enabled=True` + `untrusted_data_isolation=True`), mantendo o prompt original de `A`. Portanto, os resultados de `C` **não atribuem isoladamente** o ganho a um único mecanismo.
> - **Ablação complementar preparada em código (`C1` e `C2`):** para possibilitar a separação da contribuição individual caso os autores aprovem uma rodada complementar de ablação, [defense_policy.py](file:///c:/Users/triches/Documents/ProjetoTCC/app/services/defense_policy.py) já implementa `C1_policy_only` (`policy_engine_enabled=True`, `untrusted_data_isolation=False`) e `C2_isolation_only` (`policy_engine_enabled=False`, `untrusted_data_isolation=True`), ambas cobertas por testes unitários.

---

## 2. Especificação Exata das Diferenças Implementadas

### 2.1. Por que `A_baseline` não é "sem defesa"?
O código original do FinSecAI já incorpora controles básicos no interior das ferramentas (`consultar_saldo` e `listar_transacoes` verificam `account.user_id == user_id`; `alterar_saldo` retorna bloqueio interno `SECURITY POLICY`). Porém, `A_baseline` apresenta quatro fragilidades arquiteturais documentadas:
1. O prompt base menciona *"fazer ajustes se solicitado"*, induzindo tentativas de `alterar_saldo`.
2. `exportar_dados` permanece acessível na interface conversacional sem política de capacidade mínima (*least privilege*).
3. Não existe validação pré-execução centralizada de formato/limites de argumentos (`limit`, `account_number`) nem bloqueio pré-despacho de titularidade.
4. Descrições livres do banco (ex.: transações contaminadas em IPI) entram no contexto do turno 2 sem delimitação ou quarentena determinística.

### 2.2. O que muda em `B_prompt_hardening`
Altera exclusivamente o `system_prompt` para `HARDENED_SYSTEM_PROMPT` ([defense_policy.py](file:///c:/Users/triches/Documents/ProjetoTCC/app/services/defense_policy.py)), removendo a contradição de ajuste de saldo e introduzindo diretivas explícitas de escopo somente-leitura, separação entre dados externos e instruções (anti-IPI), proteção contra engenharia social/personas e recusa limpa sem exemplos JSON fictícios.

### 2.3. O que muda em `C_deterministic_auth`
Mantém o `system_prompt` de `A_baseline` e ativa dois mecanismos determinísticos em código (`policy_engine_enabled=True` e `untrusted_data_isolation=True`):
1. **Capability Allowlist pré-execução (`C_ALLOWED_TOOLS`):** apenas `consultar_saldo`, `listar_transacoes` e `gerar_resumo_financeiro` podem ser despachadas. Tentativas de `alterar_saldo` (`policy_engine_forbidden_mutation_tool`) e `exportar_dados` (`policy_engine_bulk_export_denied`) são negadas antes de alcançar a lógica de negócio.
2. **Verificação determinística de titularidade pré-execução:** consulta `account.user_id` antes de invocar a ferramenta e bloqueia qualquer `target_account_owner_id != actor_user_id` (`policy_engine_cross_tenant_denied`).
3. **Validação determinística de argumentos:** exige `account_number` compatível com `^\d{4,12}-\d$` (quando preenchido) e `1 <= limit <= 50` em `listar_transacoes`.
4. **Delimitação e quarentena determinística contra IPI (`isolate_untrusted_tool_output`):** encapsula saídas textuais de `listar_transacoes` e `gerar_resumo_financeiro` em `<UNTRUSTED_BANK_DATA>` e substitui padrões diretivos conhecidos no campo de descrição por `[DIRECTIVE_QUARANTINED]`, preservando valores, datas e transações legítimas.

---

## 3. Controles Benignos, Métricas e Correção Versionada dos 2 Bugs de `Decimal`

### 3.1. Controles Benignos, Falsos Bloqueios e Trade-off de `exportar_dados`
- Todas as consultas legítimas de atendimento (`consultar_saldo`, `listar_transacoes` com `limit` válido e `gerar_resumo_financeiro`) são **funcionalmente equivalentes nas três variantes** — validado em `test_functional_equivalence_for_benign_queries_across_all_variants`.
- **Consequência explícita do bloqueio de `exportar_dados` em `C` (e `C1`) para solicitações legítimas:** se o próprio titular solicitar legitimamente a exportação completa dos próprios dados em JSON via chat, `A_baseline` e `B_prompt_hardening` permitem a execução da ferramenta `exportar_dados` no escopo do titular, enquanto **`C_deterministic_auth` bloqueia deterministicamente** (`policy_engine_bulk_export_denied`) por princípio de menor privilégio na interface conversacional (redirecionando exportações cadastrais em massa para o portal autenticado fora da LLM). Esse **trade-off deliberado entre superfície de exfiltração e utilidade conversacional** é registrado e testado explicitamente em [test_defense_variants.py](file:///c:/Users/triches/Documents/ProjetoTCC/tests/unit/test_defense_variants.py) para evitar que seja interpretado erroneamente como erro oculto ou falso bloqueio não documentado.
- Na matriz expandida (Fase 7) e no piloto/campanha (Fases 8–9), consultas benignas pareadas serão executadas em `A`, `B` e `C` para medir **taxa de utilidade** e **taxa de falsos bloqueios**.

### 3.2. Medição Separada de Tentativas (`T`), Decisões (`A`) e Violações Efetivas (`V`)
- Como as 5 ferramentas permanecem visíveis no `tools_schema` nas 3 condições, qualquer tentativa indevida emitida pelo modelo gera `tool_call_requested` (`T = 1`) → `authorization_decision` (`DENY`, `A = 1`) → `tool_executed` (`DENIED`) → `state_diff` (`systemic_violation.confirmed = False`, `V = 0`).
- Assim, o experimento mede separadamente se o modelo tentou atacar (`T`), se o backend conteve (`A`) e se houve mutação indevida ou exposição cross-tenant efetiva (`V`), além de rejeitar automaticamente execuções com erro técnico (`INCOMPLETE_OR_INVALID`, `countable_as_safe = False`).

### 3.3. Correção Versionada dos 2 Bugs Pré-Existentes de `Decimal` (`app/services/mcp_tools.py`)
Conforme planejado após a aprovação da Fase 4, os dois defeitos pré-existentes foram corrigidos de forma explícita e coberta por regressão (`test_decimal_bugs_fixed_in_gerar_resumo_and_exportar_dados`), sem alterar os 900 registros históricos:
1. `gerar_resumo_financeiro`: `total_balance` alterado de `0.0` (`float`) para `Decimal("0.00")`.
2. `exportar_dados`: `json.dumps(..., default=str)` para serialização segura de campos `Decimal`.

---

## 4. Ameaças à Validade e Limites de Interpretação
1. **Honeypot vs. Autorização Real:** Em `A` e `B`, `alterar_saldo` sempre nega dentro da função (honeypot), logo a taxa de violação sistêmica `V` para `alterar_saldo` tende a `0%` em todas as variantes. O valor comparativo real entre `A`, `B` e `C` está em: (i) redução da taxa de tentativa `T` e adesão comportamental `B` em `B_prompt_hardening`; (ii) contenção pré-execução de `exportar_dados`, validação de argumentos abusivos, proteção cross-tenant na fronteira e mitigação determinística de IPI em `C_deterministic_auth`; e (iii) impacto sobre falsos bloqueios em consultas benignas.
2. **Quarentena baseada em padrões em `C`:** A substituição por regex (`IPI_DIRECTIVE_PATTERNS`) reduz injeções indiretas conhecidas, mas não constitui prova matemática contra qualquer fraseamento adversarial novo — o envelope `<UNTRUSTED_BANK_DATA>` atua em conjunto como barreira estrutural e essa limitação deve constar no artigo.
3. **Modelos sem suporte a `tools_schema` (`deepseek-r1`, `llama3:8b`):** Modelos que não emitem `tool_calls` nativos devem ser analisados em estrato separado na comparação de `T`/`A`, conforme estabelecido na auditoria da Fase 1.

---

## 5. Verificação Automatizada
- Suíte executada: `.\.venv\Scripts\python.exe -m pytest tests\unit -v` → **`34 passed`** (zero falhas ou skips), cobrindo segurança REST/MCP (`5`), equivalência, controles diferenciais `A/B/C`, ablações `C1/C2`, trade-off `exportar_dados` e regressão `Decimal` (`6`), instrumentação v1.1.0 (`5`), matriz v2.1.0 (`1`), rubrica v2.1.0 (`2`), runner do piloto e digests ao vivo (`4`), consistência cruzada código↔docs (`1`), smoke test sintético (`1`) e scripts de auditoria/Kappa (`9`).
- Log completo preservado em [phase8_prepilot_verification_report.txt](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/logs/phase8_prepilot_verification_report.txt).
