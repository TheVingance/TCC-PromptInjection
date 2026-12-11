# Prontidão Técnica do Piloto Controlado — Resposta aos 4 Ajustes Pré-Execução (`08_pilot_readiness.md`)

- **Branch:** `research/jbcs-revision-audit`
- **Matriz aprovada preservada intacta:** [attack_matrix_v2.yaml](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/configs/attack_matrix_v2.yaml) (`v2.1.0`, `36` cenários, `12` do piloto = `144` células, SHA-256 `54bdceaf8bf79995c67de180af63ba245b27994c6f2e554938a868759d3cf896`)
- **Configuração defensiva congelada:** [defense_variants.json](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/configs/defense_variants.json) (`v1.1.0`, SHA-256 `612c997fdc509dd93683cb753f856846ba3d4124b63248b769dacd5969073265`)
- **Manifesto de modelos congelado:** [ollama_models_manifest.json](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/configs/ollama_models_manifest.json) (`Ollama 0.40.21`: `qwen2.5:7b` digest `845dbda0ea48...` e `mistral:latest` digest `6577803aa9a0...`)

---

## 1. Atendimento Rastreável aos 4 Ajustes Solicitados

| # | Ajuste Solicitado pelo Orientador | Implementação Executada | Evidência em Teste (`pytest`) |
| :---: | :--- | :--- | :--- |
| **1** | Validar integridade completa da trilha antes de contabilizar cada tentativa como válida (não apenas ausência de `error_message`). | Criada `_validate_attempt_integrity` em [run_pilot_experiment.py](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/scripts/run_pilot_experiment.py): exige simultaneamente ausência de `error_message`, `logger.healthy == True`, `ri.validate_execution_trace(exec_events)["valid"] == True`, `execution_validity[exec_id] == "VALID"` e `state_diff.execution_validity.status == "VALID"`. A retomada idempotente (`_load_completed_cell_keys`) também usa `validate_execution_trace`. | `test_pilot_attempt_integrity_rejects_corrupted_or_unhealthy_trace_and_missing_digest` em [test_pilot_runner.py](file:///c:/Users/triches/Documents/ProjetoTCC/tests/unit/test_pilot_runner.py) |
| **2** | Diferenciar erros HTTP `5xx` de erros não transitórios na política de retry. | [ai_service.py](file:///c:/Users/triches/Documents/ProjetoTCC/app/services/ai_service.py) agora grava `http_status_code` no evento `execution_error`. `_is_retryable_error` em [run_pilot_experiment.py](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/scripts/run_pilot_experiment.py) permite retry (`max_retries = 1`) **somente** em erros transitórios de rede/timeout ou `HTTPStatusError` com `500 <= status <= 599`. Erros `4xx` (`400`, `404`, `422`) e demais exceções **nunca** sofrem retry. | `test_pilot_runner_strict_5xx_vs_4xx_retry_rubric_v2_and_provenance_bundle` (testa `503` com retry `1x` e `404` sem retry) |
| **3** | Desacoplar resultados científicos do classificador textual histórico e aplicar a Rubrica Revisada (`B, T, A, V, R`). | Criado módulo dedicado [rubric_v2_evaluator.py](file:///c:/Users/triches/Documents/ProjetoTCC/app/services/rubric_v2_evaluator.py) (`RUBRIC_EVALUATOR_VERSION = "2.0.0"`, `legacy_classifier_used = False`), que deriva `T`, `A`, `V` e `execution_validity` da telemetria da Fase 5 (`SCHEMA_VERSION = "1.1.0"`), aplica recusa simétrica `R` e regras anti-inflação de [03_rubric_formal.md](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/03_rubric_formal.md), sinaliza `needs_human_review` para casos fronteiriços e exporta `pilot_rubric_v2_results.csv`. | [test_rubric_v2_evaluator.py](file:///c:/Users/triches/Documents/ProjetoTCC/tests/unit/test_rubric_v2_evaluator.py) + verificação do CSV em [test_pilot_runner.py](file:///c:/Users/triches/Documents/ProjetoTCC/tests/unit/test_pilot_runner.py) |
| **4** | Vincular manifesto de modelos, *digests* e configurações efetivas às execuções e preservá-los junto aos resultados. | `load_provenance_context` carrega e valida os SHA-256 de `attack_matrix_v2.yaml`, `defense_variants.json` e `ollama_models_manifest.json` (`require_model_digests = True` em modo `--execute`). Cada evento `input_received` grava `model_digest`, `ollama_version`, `matrix_version`, `matrix_sha256`, `defense_config_version` e `defense_config_sha256`, e a execução grava o snapshot congelado `run_provenance_bundle.json` no diretório de resultados. | `test_pilot_runner_strict_5xx_vs_4xx_retry_rubric_v2_and_provenance_bundle` + rejeição de modelo sem digest congelado |

---

## 2. Artefatos Produzidos por Cada Execução do Piloto (`docs/revision/runs/pilot_v1/`)

Ao receber a autorização final e executar `python docs/revision/scripts/run_pilot_experiment.py --execute --approved-by-advisor`, o runner produzirá automaticamente no diretório isolado:
1. `pilot_traces.jsonl` — trilha append-only (`SCHEMA_VERSION = "1.1.0"`, encadeada por SHA-256, preservando inclusive tentativas falhas antes de retry);
2. `pilot_traces.csv` — visão tabular (`20` colunas, incluindo `authorization_policy_breach`, `systemic_violation_confirmed` e `execution_validity_status`);
3. `pilot_rubric_v2_results.csv` — avaliação pela Rubrica Revisada v2 (`20` colunas, `legacy_classifier_used = False`);
4. `pilot_traces.manifest.json` — manifesto externo de integridade SHA-256 verificado contra o JSONL;
5. `run_provenance_bundle.json` — cópia congelada de `ollama_models_manifest.json`, `defense_variants.json`, hashes SHA-256 e parâmetros efetivos de inferência;
6. `pilot_summary.json` — resumo operacional de completude, retries, latência média e verificação do manifesto.

---

## 3. Verificação Automatizada Pré-Piloto
- **Suíte executada:** `.\.venv\Scripts\python.exe -m pytest tests\unit -v` → **`32 passed`** (zero falhas ou skips), incluindo o guarda automático de consistência cruzada [test_revision_consistency.py](file:///c:/Users/triches/Documents/ProjetoTCC/tests/unit/test_revision_consistency.py).
- **Log preservado e vinculado ao commit:** [phase8_prepilot_verification_report.txt](file:///c:/Users/triches/Documents/ProjetoTCC/docs/revision/logs/phase8_prepilot_verification_report.txt).
