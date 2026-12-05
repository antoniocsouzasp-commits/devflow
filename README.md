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

O script histórico `scripts/poc_plan_review.py` encerra antes da execução
direta. A demonstração sintética permanece disponível em modo dry-run.

```sh
.venv/bin/python scripts/poc_review_loop.py --task examples/task-001.json --dry-run
```

### Mission Control

Consulte os artefatos locais supervisionados com a interface JSON ou com o
painel de terminal opcional. Use o ambiente aprovado com o extra
`devflow[tui]` (Textual 8.2.8) para abrir o painel.

```sh
python -m devflow.monitor --root PATH
python -m devflow.monitor.tui --root PATH
```

Use **1–6** para alternar entre as seis visões, **Tab** para mudar o foco,
as setas ou o mouse para selecionar tarefas, **R** para atualizar e **Q**
para sair. O painel atualiza os dados locais a cada cinco segundos e sinaliza
quando está exibindo um snapshot desatualizado após uma falha de leitura.

O painel é somente leitura. Atividade de operadores, progresso, tempo
decorrido, custo, cota e verificação remota ao vivo ficam fora do
monitoramento. Os eventos usam os horários registrados nos artefatos e o
commit remoto exibido vem do registro local de promoção.
[ADR 0006](docs/adr/0006-mission-control.md)

## Segurança

- Utilizar exclusivamente dados sintéticos na PoC.
- Não acessar credenciais financeiras.
- Não executar agentes autonomamente em produção.
- Não desabilitar AppArmor ou mecanismos de sandbox.
- Não versionar artefatos de execução.
- Não autorizar implementação automaticamente nesta fase.

## Status

O snapshot protegido e a configuração corrigida estão instalados segundo o
registro do operador. Os dois listeners de produção estão inativos. O registro
inclui 36 verificações operacionais de IPC, 72 verificações transitórias de
isolamento e 12 cenários de contenção. O histórico das correções e os hashes
dos manifestos estão no [status operacional](docs/STATUS.md#operator-supplied-installed-baseline).

DF-005.9-B2 implementa admissão de tentativa única, registro SQLite e bloqueio
global de tentativas não reconciliadas no ambiente sintético do repositório.
A revisão do arquiteto e a validação no host continuam pendentes. A execução
real de provedores permanece bloqueada. [ADR 0003](docs/adr/0003-one-shot-execution-admission.md)

## Desenvolvimento supervisionado

Execute o CLI a partir de uma instalação DEVFLOW confiável. Use um diretório
de evidências gravável fora do repositório de origem. O exemplo fixa a
baseline histórica de DF-BOOT-01-B-R2. Para a primeira tarefa sobre este fluxo,
atualize o JSON e a autorização para o commit revisado que inclui o CLI.

```sh
ROOT=/tmp/devflow-supervised
BASELINE=a4a757f83d0a2b0b1221f6552140221a1f917855
.venv/bin/python -m devflow.development --root "$ROOT" prepare \
  examples/development-task.json --source "$PWD" --approve-baseline "$BASELINE"
.venv/bin/python -m devflow.development --root "$ROOT" status DF-SELF-01
```

Abra `prompt.txt` no diretório retornado. Inicie e supervisione a sessão de
programação diretamente no checkout `workspace`. Encerre a sessão
antes de coletar as alterações.

```sh
.venv/bin/python -m devflow.development --root "$ROOT" collect DF-SELF-01
.venv/bin/python -m devflow.development --root "$ROOT" status DF-SELF-01
# Após revisar review.diff e candidate.json, atribua SHA ao hash aprovado.
.venv/bin/python -m devflow.development --root "$ROOT" validate DF-SELF-01 \
  --authorize-candidate "$SHA"
```

A validação executa testes somente quando o isolamento local está disponível.
O resultado de qualidade exige revisão humana. O Security Gate de produção
permanece **BLOCKED**. [ADR 0005](docs/adr/0005-supervised-development.md)
