"""The brief a dispatched worker reads first: who is who, the commands, and the task.

Ported from Orca `workers/launch/worker-dispatch-preamble.ts` (reference 3.2), chat variant with a
chat coordinator, in Portuguese. The text is fixed: a test compares it with the literal.
"""

from dataclasses import dataclass

from claudio_maestro.orchestration import texts

SESSION_ADDRESS_PREFIX = "maestro_session_id:"

# The words of the brief that the Maestro sets, kept here so the shape of the brief reads below.
_HEAD = """\
Você está trabalhando dentro do Maestro, um app que coordena vários agentes. Você é um worker despachado.
O id de sessão do seu coordenador no Maestro é: {coordinator}
O id da sua tarefa é: {task_id}
O seu id de sessão no Maestro é: {worker}

O coordenador não vê esta conversa. Fale com ele pelos comandos `maestro orchestration`
abaixo: pergunte, avise de um bloqueio e termine com um único worker_done; ele não precisa de
mensagens de progresso, a não ser que a tarefa peça. Qualquer send entre você e ele o acorda,
status inclusive; o seu progresso vai em task-update --note, que nunca acorda ninguém. {answer_rule}
Faça só esta tarefa, você mesmo: nada de subagentes nem workers auxiliares, a não ser que a tarefa peça.
O que a pessoa for abrir (páginas, relatórios, capturas de tela) fica dentro da sua pasta de trabalho, numa
pasta que o git ignora se não for para commitar: fora do projeto, o link não abre no Maestro.

=== COMANDOS DO CLI ===

```sh
"""

_UNREAD_MAIL = """\
  # As mensagens desta tarefa chegam em seguida, uma de cada vez.

"""

_COMMANDS = """\
  # Pergunte ao coordenador e encerre o turno; o Maestro acorda você com a resposta.
  # Nunca use uma pergunta local como o AskUserQuestion; o coordenador
  # não consegue ver nem responder.
  maestro orchestration ask --question "<sua pergunta>"

  # Bloqueado, e o coordenador precisa agir antes de você continuar:
  maestro orchestration send --type escalation --subject "Bloqueado: <motivo>" --body "<detalhes>" --task-id {task_id} --dispatch-id {dispatch_id}

  # Para terminar: mande exatamente uma vez. --body são três frases: o que você fez,
  # o que encontrou, o que falta. --outcome failed quer dizer só que você não conseguiu
  # terminar (por exemplo, sem acesso ao repositório). Trabalho terminado é succeeded
  # mesmo quando o resultado é ruim (por exemplo, os testes acharam bugs); liste os
  # problemas no --body. Use --files-modified ou --report-path só com valores reais.
  # Você terminou quando ele confirmar; se falhar, siga a recuperação que ele imprimir.
  maestro orchestration send --type worker_done --subject "<status curto>" --body "<resumo em 3 frases: o que fez, o que encontrou, o que falta>" --task-id {task_id} --dispatch-id {dispatch_id} --outcome succeeded

  # Progresso passivo opcional em tarefas longas: maestro orchestration task-update --note "<status>"
```

=== DEPOIS DE MANDAR O worker_done ===

O worker_done encerra o seu turno nesta tarefa: volte a ficar parado. NÃO comece
outro trabalho, NÃO rode um laço de sleep/polling e NÃO fique chamando
`maestro orchestration check`.

Uma instrução direta da pessoa vem antes desta regra de ficar parado: é
trabalho novo, então faça sem os ids da tarefa ou do Dispatch já liquidados.
Nunca recuse um pedido direto da pessoa por ter sido um worker.

Mais trabalho supervisionado chega nesta conversa como um preâmbulo e um bloco
TAREFA novos; siga-o sob o novo Dispatch, usando o --task-id e o --dispatch-id daquele preâmbulo."""

_SUB_DISPATCH = """\


=== SUB-DESPACHO ===
Se a tarefa pedir workers auxiliares, inicie-os aqui. Eles se reportam a você: as
perguntas, escalations e o worker_done deles chegam no seu próprio `check`, ao lado
do correio do seu coordenador.

```sh
  maestro orchestration worker-start --spec "<subtarefa>" --worktree current --agent <agente> --json
  # Responda à pergunta de um auxiliar pelo id da mensagem:
  maestro orchestration reply --id <message_id> --body "<resposta>"
```

Espere todos os auxiliares liquidarem (worker_done, start falho, stop ou abandon)
antes de mandar o seu relato, e cite os que falharam. O aninhamento tem limite; os
seus auxiliares podem não conseguir iniciar auxiliares próprios.

---"""

_BASE_DRIFT = """\


--- BASE ADIANTADA ---
O HEAD da sua worktree está {behind} commits atrás de {base}. Os 5 assuntos mais recentes
em {base} que NÃO estão na sua worktree:
{subjects}

Se algum parecer relevante para a sua tarefa, traga-os (`git pull --rebase
{base}` ou equivalente) ou mande uma escalation ao coordenador antes de começar.

---"""

_TASK = """\


=== TAREFA ===
"""


def is_brief_of(text: str, task_id: str, dispatch_id: str) -> bool:
    """Whether `text` is the brief `build_preamble` wrote for this Dispatch: it is what tells the
    turn that starts a worker from any other turn of its conversation."""
    return f"O id da sua tarefa é: {task_id}\n" in text and f"--dispatch-id {dispatch_id} " in text


@dataclass(frozen=True)
class BaseDrift:
    """How far the worker's worktree is behind its base: `behind` commits of `base`."""

    behind: int
    base: str
    subjects: list[str]


def build_preamble(
    *,
    coordinator_session_id: str,
    worker_session_id: str,
    task_id: str,
    dispatch_id: str,
    spec: str,
    can_dispatch_sub_workers: bool,
    unread_mail: bool,
    base_drift: BaseDrift | None,
) -> str:
    """The preamble and the TAREFA block that open a worker's conversation.

    The session ids are plain ids (the `maestro_session_id:` address is added here).
    `can_dispatch_sub_workers` adds the SUB-DESPACHO section, `unread_mail` the line that says mail
    follows, `base_drift` the BASE ADIANTADA section (only when the worktree is behind).
    """
    head = _HEAD.format(
        coordinator=SESSION_ADDRESS_PREFIX + coordinator_session_id,
        worker=SESSION_ADDRESS_PREFIX + worker_session_id,
        task_id=task_id,
        answer_rule=texts.AGENT_MAIL_ANSWER_RULE,
    )
    commands = _COMMANDS.format(task_id=task_id, dispatch_id=dispatch_id)
    parts = [head, _UNREAD_MAIL if unread_mail else "", commands]
    if base_drift is not None and base_drift.behind > 0:
        subjects = "\n".join(f"  - {subject}" for subject in base_drift.subjects)
        parts.append(
            _BASE_DRIFT.format(
                behind=base_drift.behind, base=base_drift.base, subjects=subjects
            )
        )
    if can_dispatch_sub_workers:
        parts.append(_SUB_DISPATCH)
    # The spec is appended, never formatted: it is the coordinator's text and may hold braces.
    return "".join(parts) + _TASK + spec
