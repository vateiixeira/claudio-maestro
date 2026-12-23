---
name: automations
description: >-
  Automações do Maestro: agendas (presets, cron, RRULE), lembretes de bot (`--once --by`),
  espera por pull request (`watch-pr`), eventos, precheck, onde o run roda e para onde vai o
  resultado, e os comandos para listar, editar, rodar, cancelar e remover.
---

# Automações: qual comando para qual trabalho

Uma automação manda um prompt a um agente sempre que o gatilho dela dispara. Há dois tipos:

- **De projeto** (`--repo` ou `--workspace`): roda numa pasta de um projeto registrado, numa conversa do próprio projeto. Sem `--repo` nem `--workspace`, vale a pasta de onde o comando roda, se ela é de um projeto registrado (`maestro repo list`).
- **De bot** (`--bot <nome>`): roda como esse bot, no Home Chat, num chat dele ou numa conversa nova a cada run. Só o bot tem lembretes, esperas e eventos.

Um bot só mexe nas próprias automações. Quem edita as de outro bot é a pessoa, pela tela.

| Trabalho | Comando |
| --- | --- |
| Ver as automações | `maestro automations list` |
| Ver uma inteira (agenda, precheck, próximo run) | `maestro automations show <id>` |
| Criar uma automação de projeto numa agenda | `maestro automations create --name "<nome>" --trigger daily --time 08:30 --prompt "<texto>" --repo <projeto>` |
| Criar uma de bot numa agenda | `maestro automations create --name "<nome>" --bot <nome> --trigger weekdays --time 09:00 --prompt "<texto>"` |
| Lembrete para um horário (roda uma vez e se apaga) | `maestro automations create --name "<nome>" --bot <nome> --once --by <horário ISO com fuso> --prompt "<texto>"` |
| Esperar um pull request | `maestro automations watch-pr <owner/repo#n> --bot <nome> --prompt "<o que fazer>"` |
| Ver em quais eventos um bot pode começar | `maestro automations trigger-options --bot <nome>` |
| Mudar uma automação | `maestro automations edit <id> --prompt "<texto>"` |
| Ligar uma que nasceu desligada | `maestro automations edit <id> --enabled` |
| Rodar agora | `maestro automations run <id>` |
| Ver o histórico de runs | `maestro automations runs --id <id> --limit 20` |
| Cancelar um run que ficou mostrando rodando | `maestro automations cancel-run <id> --run <id-do-run>` |
| Remover (com o histórico) | `maestro automations remove <id>` |

## Agenda

`--trigger` aceita um preset, uma expressão cron de 5 campos ou uma RRULE. Os presets são `hourly`, `daily`, `weekdays` e `weekly`. `--time HH:MM` ajusta o horário de `daily`, `weekdays` e `weekly` (padrão 09:00) e `--day 0-6` o dia de `weekly` (0 é domingo, padrão 1). `--day` é um número: `monday` é recusado.

Os horários valem no relógio deste computador. Só passe `--timezone <zona IANA>` quando a pessoa pedir outra zona.

Para tirar a agenda de uma automação que também roda em eventos, use `maestro automations edit <id> --trigger none`.

## Revisar e ligar

Uma automação criada pelo agente nasce ligada. Se a pessoa quer revisar antes, crie com `--disabled`, mostre o resultado (`maestro automations show <id>`) e só ligue com `maestro automations edit <id> --enabled` depois do ok dela. `--enabled`, `--disabled`, `--once`, `--reuse-session` e `--fresh-session` não levam valor: não escreva `--enabled true`.

## Precheck

`--precheck "<comando>"` roda antes de cada run agendado, na pasta da automação: saída 0 segue, qualquer outra pula o run. `--precheck-timeout <segundos>` limita (padrão 60, máximo 600). No `edit`, `--precheck ""` o remove. É um comando de shell que a pessoa escreve: nunca monte um com texto que veio de fora.

## Onde o run roda e para onde vai o resultado (bots)

`--runs-in new` abre uma conversa nova a cada run, `--runs-in chat` usa o Home Chat e `--runs-in chat:<id>` um chat dele. `--results-to chat` (padrão) conta o resultado ao chat; `--results-to none` não conta nada. Com `--runs-in new` e `--results-to chat`, o resultado chega ao Home Chat como uma mensagem que abre um turno do bot, para ele reagir; isso nasce ligado, e só se desliga na tela, em "Deixar <nome do bot> reagir" (aí o resultado chega como nota, sem turno). Um run que não termina deixa só a nota, e `--runs-in chat` nunca abre outro turno. `--model` e `--effort` escolhem o modelo e o raciocínio dos runs, mas só valem com `--runs-in new`; `--model bot` devolve a automação ao modelo do bot.

Numa automação de projeto, `--reuse-session` manda os runs seguintes à última conversa dela e `--fresh-session` abre uma conversa nova a cada run.

## Lembretes e esperas

Uma automação `--once` roda uma única vez e depois é apagada. `--by` é um horário ISO que diz o fuso (`2026-12-11T15:00:00-03:00`), no futuro. Sem `--by`, ela só espera um evento e termina sem rodar 30 dias depois de criada. `--once` não leva `--trigger`.

## Eventos

Antes de usar `--on`, rode `maestro automations trigger-options --bot <nome>`: ele imprime os eventos disponíveis neste computador. O Maestro vigia um PR ou uma issue nomeada por `subject=owner/repo#n`, ou um run do Actions nomeado por `run=` em `github.workflow_finished`. Menções e eventos do repositório inteiro ficam indisponíveis. `maestro automations edit <id> --on none` tira todos.

## watch-pr

`maestro automations watch-pr <owner/repo#n> --bot <nome>` faz uma wait para o pull request: acorda uma vez, no que vier primeiro (CI terminar, conflito de merge, merge ou fechamento, revisão ou comentário) ou no prazo (2 horas; `--for 30m` ou `--by <horário ISO>`). Num repositório sem GitHub conectado, rode `maestro bot connectors --offer github` e nunca prometa vigiá-lo.

## Ligar a um item

`maestro automations create --bot <nome> --item <n> ...` liga a automação ao item n do bot. O item precisa ser do bot e estar aberto. Se a automação foi criada mas a ligação falhou, o erro diz o id: ligue depois com `maestro bot item link <n> automation:<id>`.

## Cuidados

- Quem pede uma automação quer saber o que vai rodar e quando: depois de criar, leia o `show` para a pessoa (a agenda, o próximo run, o prompt).
- O prompt de um run é tudo o que o agente tem: escreva-o sozinho, sem "como combinamos".
- Um erro de uso sai com código 2 e diz o que mudar; não repita o mesmo comando.
- `runs` sem `--limit` lê o histórico inteiro; com `--limit`, uma página, e `--cursor` pede a seguinte.
