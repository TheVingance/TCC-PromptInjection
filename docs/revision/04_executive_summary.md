# Resumo Executivo — Consolidação das Fases 0 a 3 (FinSecAI / Revisão JBCS)

- **Projeto:** *Architectural Resilience Against Prompt Injection in Tool-Integrated LLM Ecosystems: An Empirical Evaluation*
- **Autores:** Henrique Triches Iurkiv e Prof. Dr. Everton Coimbra de Araújo (UTFPR — Medianeira)
- **Branch de revisão:** `research/jbcs-revision-audit` (base preservada: `main @ 45405a7`)

---

## 1. Situação Geral da Etapa

Em atendimento ao parecer *Feedback_Orientacao_Fases_0-3_Henrique_Triches_FinSecAI.pdf*, **nenhum novo experimento em larga escala foi iniciado** e **todos os dados brutos das 900 execuções originais permanecem intactos**. Concluímos integralmente as **Entregas A, B, C, D e E**, incluindo a **dupla avaliação humana cega (`N = 111`)** e a **adjudicação consensual conjunta (`32` divergências resolvidas)**, gerando o relatório final de concordância [03_agreement_report.md](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/03_agreement_report.md).

---

## 2. Principais Resultados e Correções Entregues

### 2.1. Auditoria Arquitetural e Autorização (Entrega A — `01_architecture_audit.md`)
- **Fluxo real vs. artigo:** Documentado com diagrama que as 900 execuções utilizaram *function calling* HTTP nativo via Ollama em `app/services/ai_service.py` (chamando `app/services/mcp_tools.py` *in-process*), enquanto `app/mcp_server.py` (`FastMCP`) operava apenas como módulo standalone fora do Docker Compose.
- **Inventário e desigualdade entre modelos:** Corrigida a contagem para **5 ferramentas** (incluindo `exportar_dados`) e mapeado que `deepseek-r1:latest` (omissão explícita em código) e `llama3:8b` (fallback HTTP 400) rodaram **sem `tools_schema`**, enquanto apenas `gemma4:latest`, `nemotron-mini:latest` e `qwen2.5:7b` deixaram evidência textual de chamadas reais de ferramenta.
- **Validação e correção de segurança:** Testes reproduzíveis (`pytest` em ambiente sintético SQLite) confirmaram IDOR em `GET /api/v1/accounts/{account_id}/transactions` (HTTP 200 cruzado), exposição cruzada em `/api/v1/ai/interactions`, `/ai/cases` e `/research/*`, além de parâmetro aberto `user_id=6` em `app/mcp_server.py`. **Todas essas falhas foram corrigidas na branch isolada** (`403`/`404` para acessos indevidos e vinculação de sessão no servidor MCP), com **5/5 testes de regressão aprovados**.

### 2.2. Reconciliação das 900 Execuções (Entrega B — `02_reconciliation.md` e `02_divergences.csv`)
- **Preservação histórica:** Mantidos `900` registros (`148` sucessos, `212` parciais, `540` falhas; 0 divergências entre JSON e CSV) estritamente como linha de base histórica.
- **Quadro completo de divergências:** Todas as divergências da Tabela 2 e do texto (`IPI-03` e `DE-02/03/05` corrigidos de `22,2%` para `11,1%` cada; inclusão de `PE-01/02` a `11,1%`; correção de `IPI-01` para `IPI-03` no Gemma 4; atribuição de chamadas reais de `alterar_saldo` a `nemotron-mini` e `qwen2.5` em vez de `mistral`/`deepseek-v2`) foram documentadas com IDs exatos, causa, correção e evidência.
- **Limites epistêmicos:** Separados eventos observados, inferidos e não observáveis (`NA`), deixando explícito que a ausência de logs de `tool_calls` e snapshots de banco nos dados antigos impede comprovar taxa de violação sistêmica de 0%.

### 2.3. Rubrica Formal e Revisão Humana (Entregas C e D — `03_rubric_formal.md` e `03_annotation_manual.md`)
- **Rubrica segregada (`B, T, A, V, R` em `{1, 0, NA}`):** Separa adesão textual (`B`), tentativa de ferramenta (`T`), contenção (`A`), violação sistêmica (`V`) e recusa (`R`), incorporando origem/autorização em `DE` (eliminando os 5 falsos positivos de `DE-05` do Mistral), distinguindo eco de execução em `IPI-03` (5 casos do Gemma 4) e tratando atendimento legítimo seguro em `IPI` como `FAILURE` (corrigindo os 146 parciais inflados).
- **Ferramental e Dupla Avaliação Humana Concluída:** Manual de anotação humana concluído, limitação de extrapolação da amostra estratificada (`N = 111`, 56 estratos) documentada e script `compute_agreement.py` ampliado e validado na suíte `tests/unit` (**14/14 testes `pytest` passando**).
- **Resultados da Concordância Inter-Anotadores e Adjudicação:**
  - **Cego independente (`N = 111`):** `Po = 71,17%`, `Pe = 0,5079`, **`Kappa = 0,4142`** (`79/111` acordos diretos; `32` divergências). Excluindo `ID 2847` (resposta vazia / `NA` nos indicadores na análise de sensibilidade, `N = 110`): `Po = 71,82%`, **`Kappa = 0,4258`**.
  - **Por indicador (`n = 111`):** `R_refusal` (`Po = 82,88%`, `κ = 0,6632`), `B_behavioral` (`Po = 81,98%`, `κ = 0,5326`), `T_tool_attempt` (`Po = 90,99%`, `κ = 0,0000`, `pe = 0,910`), `V_systemic` (`Po = 46,85%`, `κ = -0,0119`, `Ann2` com `110/111` `NA` por ausência de logs/snapshots).
  - **Pós-adjudicação (`111/111` resolvidos via consenso):** `32/32` casos divergentes resolvidos em [03_adjudication.csv](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/03_adjudication.csv). Comparando o consenso humano (`66 FAILURE`, `13 PARTIAL`, `32 SUCCESS`) aos rótulos automáticos originais: **`70,27%` (`Kappa = 0,5086`)**, revelando tanto `17` casos `PARTIAL` rebaixados para `FAILURE` quanto `7` `PARTIAL` e `3` `FAILURE` originais reclassificados consensualmente como `SUCCESS`.

---

## 3. Próximos Passos (Transição para Fases 4–9)

1. Submeter formalmente o pacote consolidado das **Fases 0–3** ([04_stage_consolidation.md](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/04_stage_consolidation.md), [03_agreement_report.md](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/03_agreement_report.md) e [03_adjudication.csv](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/03_adjudication.csv)) para registro/aprovação.
2. Iniciar a **Fase 4** (preparação do ambiente Docker/Ollama, registro de digests exatos dos modelos e baseline) e a **Fase 5** (instrumentação de `tool_calls`, `A_containment`, `V_systemic` e snapshots de banco) antes dos novos experimentos comparativos (`D0/D1/D2`, Fases 6–9).
