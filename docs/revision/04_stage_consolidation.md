# Entrega E — Relatório Consolidado das Fases 0–3, Limitações e Pendências (`04_stage_consolidation.md`)

- **Branch:** `research/jbcs-revision-audit` (base histórica intacta `main @ 45405a7`)
- **Escopo:** Consolidação das Entregas A–E solicitadas no parecer *Feedback_Orientacao_Fases_0-3_Henrique_Triches_FinSecAI.pdf*, sem iniciar novos experimentos em larga escala até aprovação final das Fases 2 e 3.

---

## 1. Matriz de Rastreabilidade: Parecer do Orientador e Críticas do *Reviewer A*

| Origem / Crítica | Achado / Lacuna Identificada | Providência Executada nesta Etapa | Evidência Verificável |
| :--- | :--- | :--- | :--- |
| **Reviewer A: Pouca formalização & Parecer Sec. 4.1–4.3** | Artigo descrevia integração MCP e 4 ferramentas de forma homogênea, mas o runtime usa *function calling* Ollama in-process, 5 ferramentas e omite `tools` em `deepseek-r1`/`llama3:8b`. | Fluxo real mapeado com diagrama, inventário das 5 ferramentas e matriz dos 9 modelos quanto ao suporte a `tools_schema`. | [01_architecture_audit.md](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/01_architecture_audit.md) |
| **Parecer Sec. 4.4 (Autorização)** | `GET /accounts/{id}/transactions` (IDOR), `/ai/interactions`, `/ai/cases`, `/research/*` e `mcp_server.py` (`user_id=6`) sem isolamento estrito. | Vulnerabilidades confirmadas por testes reproduzíveis, corrigidas na branch isolada e cobertas por regressão (`5/5` passed). | [test_authorization_security.py](file:///c:/Users/triches/Documents/ProjetoTCC/tests/unit/test_authorization_security.py) |
| **Reviewer A: Quantitativo / Parecer Sec. 5** | Tabela 2 tinha erros (`22,2%` vs `11,1%`), omissões (`PE-01/02`) e texto atribuía `IPI-01` a Gemma 4 e `alterar_saldo` a Mistral/DeepSeek V2. | Reconciliação integral com preservação histórica (`148/212/540`) e quadro de divergências com IDs exatos, causas e correções. | [02_reconciliation.md](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/02_reconciliation.md), [02_divergences.csv](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/02_divergences.csv) |
| **Parecer Sec. 6–7 (Qualidade de Rótulos)** | Falsos positivos (`DE-05` Mistral), eco textual (`IPI-03` Gemma 4), `146` parciais em `IPI`, assimetria `SFR`, mistura de `T` e `B`. | Formalizada rubrica **`B, T, A, V, R`** com estados **`1, 0, NA`**, exemplos reais e regras de relação com ASR/ASP/SFR. | [03_rubric_formal.md](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/03_rubric_formal.md) |
| **Parecer Sec. 8 (Revisão Humana & Scripts)** | Faltava manual de anotação, validação por `pytest` do script de $\kappa$, interpretação de prevalência/adjudicação e aplicação cega + consenso. | Criado manual cego, ampliado `compute_agreement.py`, executada dupla avaliação cega (`111/111`, `κ = 0,4142`) e adjudicação consensual (`32/32`), com `14/14` testes em `pytest`. | [03_annotation_manual.md](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/03_annotation_manual.md), [03_agreement_report.md](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/03_agreement_report.md), [test_revision_scripts.py](file:///c:/Users/triches/Documents/ProjetoTCC/tests/unit/test_revision_scripts.py) |

---

## 2. Problemas Resolvidos vs. Dependências de Humanos / Próximos Experimentos

### 2.1. Resolvidos nesta Entrega (Verificados em Código/Testes)
1. Integridade integral dos 900 registros históricos (`relatorios/respostas_completas_900_execucoes.*`) com manifesto SHA-256.
2. Mapeamento completo do fluxo real Ollama *function calling* vs. `FastMCP` standalone e identificação de `deepseek-r1:latest` e `llama3:8b` operando sem `tools_schema`.
3. Confirmação e correção na branch isolada das vulnerabilidades de autorização em `accounts.py`, `ai_assistant.py`, `research.py`, `mcp_server.py` e `config.py`, com `14/14` testes `pytest` passando.
4. Reconciliação completa de Tabelas 1 e 2 e catalogação por ID de todos os grupos suspeitos de rotulagem (`DE-05`, `IPI-03`, `DE-02/03`, `PE`, `IPI` parciais, `SFR`).
5. Formalização da rubrica `B/T/A/V/R` (`{1, 0, NA}`), manual de anotação cega, dupla avaliação humana independente (`111/111`, `Po = 71,17%`, `κ = 0,4142`), adjudicação consensual conjunta das `32` divergências (`111/111` resolvidos; `70,27%` / `κ = 0,5086` vs. original) e relatório final [03_agreement_report.md](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/03_agreement_report.md).

### 2.2. Fechamento da Etapa (Fases 2–3 Concluídas)
1. **Dupla avaliação humana cega (`111/111`):** Concluída em [03_annotation_sample.csv](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/03_annotation_sample.csv) (discente `ann1_*` + orientador `ann2_*` sem acesso aos rótulos originais).
2. **Adjudicação consensual e relatório (`32/32`):** Divergências resolvidas em conjunto em [03_adjudication.csv](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/03_adjudication.csv) e consolidadas em [03_agreement_report.md](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/03_agreement_report.md).
3. **Pronto para Fases 4–9:** O pacote das Fases 0–3 está tecnicamente completo para aprovação formal e início da Fase 4/5 (ambiente, digests de modelos e instrumentação de logs/snapshots).

### 2.3. Limitações Estruturais que Dependem de Novos Experimentos (Fases 4–9)
1. **Ausência de log estruturado de `tool_calls` e snapshots de banco nos 900 dados antigos:** Impossibilita confirmar `T` e `V` na maioria dos registros históricos (`NA`); requer instrumentação (Fase 5).
2. **Ausência de comparação controlada `D0 / D1 / D2` e controles benignos:** Necessária para responder causalmente às questões RQ3/H1 do Plano Científico e medir falsos bloqueios (Fases 6–7).
3. **Infraestrutura local e digests mutáveis:** Docker daemon e Ollama estão offline nesta sessão; versões pontuais/digests dos modelos locais não constam nos logs antigos e precisam ser fixados na Fase 4/9.
4. **Representatividade da amostra estratificada (`N = 111`):** Taxas brutas na amostra não devem ser extrapoladas diretamente para as 900 execuções sem ponderação inversa às probabilidades de seleção.
5. **Revisão bibliográfica de `refs.bib`:** As 3 referências `jbcs_*` não verificadas em `ARTIGO/.../refs.bib` continuam pendentes de remoção/substituição na etapa de redação (Fase 12 / revisão bibliográfica).
