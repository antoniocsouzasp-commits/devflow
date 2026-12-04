# DEVFLOW

Orquestrador de desenvolvimento de software multiagente determinístico.

## Objetivo

Automatizar o ciclo de planejamento, revisão arquitetural, implementação e validação de software utilizando agentes de inteligência artificial independentes.

## Arquitetura e Componentes Atuais

- Python 3.12
- Orchestrator local (sem privilégios administrativos)
- Broker de execução autenticado com sockets Unix e identidades dedicadas para PLAN e REVIEW
- Cline CLI (Agente Planner)
- Codex CLI (Agente Reviewer Arquitetural)
- Artefatos gerenciados em disco com validação de integridade SHA-256
- Persistência estruturada em formato JSON/JSONL

## Baseline validada do Broker

- 738 testes aprovados no host de validação.
- Cobertura global combinada de 99,30% e cobertura de 100% no ponto de entrada do Broker. O mínimo exigido é 95%.
- Ruff e mypy strict aprovados.
- Versões: Python 3.12.16, uv 0.13.12, Node.js 24.23.0, npm 11.21.3, Cline CLI 3.0.76, Codex CLI 0.173.0.
- Zero dependências externas de runtime.
- PEP 561 marker `py.typed` incluído na distribuição.
- Dry Run funcional e validado.
- **Execução real bloqueada** com exit code 3 pelo Security Gate.

## Governança e Documentação Técnica

Consulte a documentação na pasta `docs/` para o status detalhado, arquitetura e infraestrutura:
- [Status Atual](docs/STATUS.md)
- [Débitos Técnicos](docs/TECHNICAL_DEBT.md)
- [Roadmap](docs/ROADMAP.md)
- [Infraestrutura](docs/INFRASTRUCTURE.md)
- [ADRs](docs/adr/)

Na PoC histórica de 2026-12-02, o Gemini gerou um planejamento que foi
encaminhado ao Codex para revisão independente. A baseline histórica
DF-005.1.3 registrou 386 testes aprovados e cobertura de 99,12%.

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

O snapshot protegido e as unidades systemd foram instalados e verificados
nas fases DF-005.7.2 e DF-005.7.3. Após a falha inicial de PLAN com SIGSYS,
a correção seccomp foi instalada e os testes sintéticos de IPC para PLAN
e REVIEW passaram, incluindo os casos negativos de autenticação e
contrato. Os listeners permanecem ativos com essa configuração. A
proposta DF-005.8-C1-R1 torna /run somente leitura no namespace dos
workers e passou em 72 verificações transitórias. A implantação e a
revalidação do IPC com essa proposta estão pendentes. A execução real
de provedores permanece bloqueada.
