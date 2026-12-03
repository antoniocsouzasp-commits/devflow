# DEVFLOW - Technical Debt

| ID | Description | Priority | Status |
|---|---|---|---|
| DF-TD-001 | Preserve partial logs on timeout | HIGH | OPEN (Parcialmente endereçado localmente pelo ProcessRunner; pendente no Execution Broker) |
| DF-TD-002 | Validate JSON Schema locally | HIGH | OPEN (Verificar validação local estrita do schema do Reviewer) |
| DF-TD-003 | Persist interrupted execution status | HIGH | OPEN (Recuperação estruturada de execuções interrompidas permanece pendente) |
| DF-TD-004 | Enforce task execution budgets | HIGH | OPEN (Políticas de interrupção em USD 0.25 implementadas; teto financeiro preventivo garantido pendente) |
| DF-TD-005 | Bind approvals to exact plan hashes | HIGH | OPEN (Vínculo SHA-256 implementado; sujeito aos limites do threat model) |
| DF-TD-006 | Enforce preventive agent isolation | CRITICAL | OPEN (Arquitetura estrutural desenhada via ADR-0002; contenção preventiva no OS pendente) |
| DF-TD-007 | Validate full Codex agent sandbox execution | HIGH | OPEN (Sandbox validado sob UID 1001 na PoC; validação sob UID 1003 e nova sessão pendentes) |
| DF-TD-008 | Reject contradictory review decisions | HIGH | OPEN (Validação determinística parcialmente implementada; manter rastreabilidade) |
| DF-TD-009 | Validate Cline ACP permission controls | HIGH | OPEN (Controles preventivos e isolamento pendentes do Broker) |
| DF-TD-010 | Isolate agents from SSH and personal credentials | CRITICAL | OPEN (Segregação validada nos testes de sistema; isolamento em execução pendente) |
| DF-TD-011 | Terminate descendant processes on timeout | HIGH | OPEN (Process group gerenciado via killpg; contenção real definitiva via Cgroups pendente) |
| DF-TD-012 | Validate event contracts and terminal states | HIGH | OPEN (Parsers estritos implementados; contratos de ciclo de vida IPC pendentes) |
| DF-TD-013 | Verify Codex model selection and record model identity | MEDIUM | OPEN (Identificação real e travada do modelo do Reviewer pendente) |
| DF-TD-014 | Control inherited environment and agent configuration | CRITICAL | OPEN (Runtime protegido validado; sanitização efetiva de variáveis e configs pendente) |

## Production gate

Critical security debts must be resolved before autonomous execution against HOMEFINANCE or other sensitive projects.
