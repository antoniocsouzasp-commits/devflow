# DEVFLOW

Orquestrador de desenvolvimento de software multiagente.

## Objetivo

Automatizar o ciclo de planejamento, revisão arquitetural,
implementação e validação de software utilizando agentes
de inteligência artificial independentes.

## Arquitetura pretendida

- Python 3.12
- SQLite
- Cline CLI
- Google Gemini Pro: planejamento
- Google Gemini Flash: implementação
- OpenAI Codex: revisão arquitetural e de código
- Git: versionamento
- Policy Engine: controle de operações

## Versões validadas

- Python: 3.12.16
- SQLite: 3.54.1
- Cline CLI: 3.0.76
- Codex CLI: 0.173.0
- Bubblewrap: 0.11.1

## Proof of Concept

O fluxo PLAN -> REVIEW foi validado em 2026-12-02.

O Gemini gera um planejamento que é encaminhado
automaticamente ao Codex para revisão independente.

Decisões possíveis:

- APPROVED
- REVISION_REQUIRED
- BLOCKED

## Executar

.venv/bin/python scripts/poc_plan_review.py

## Segurança

- Utilizar exclusivamente dados sintéticos na PoC.
- Não acessar credenciais financeiras.
- Não executar agentes autonomamente em produção.
- Não desabilitar AppArmor ou mecanismos de sandbox.
- Não versionar artefatos de execução.
- Não autorizar implementação automaticamente nesta fase.

## Status

PoC PLAN -> REVIEW validada.
Loop de revisão ainda não implementado.
