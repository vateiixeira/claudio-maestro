"""The texts of the automations: schedule labels, refusals, run errors, notes and the CLI.

Every constant is the literal of the texts appendix of part 4A (section 1); `tests/automations/test_texts.py`
compares each one. The refusal texts stored in a run (`error`) are constants on purpose: folding a repeated
skip compares the `error` byte for byte.
"""

from claudio_maestro.bots.look_texts import LOOK_AROUND_REFUSAL  # noqa: F401
from claudio_maestro.bots.tidy_texts import TIDY_UP_REFUSAL  # noqa: F401

SCHEDULE_HOURLY = "De hora em hora, aos :{minute:02d}"          # "Hourly at :30"
SCHEDULE_DAILY = "Todo dia às {time}"                           # "Daily at 9:00 AM"
SCHEDULE_WEEKDAYS = "Dias úteis às {time}"                      # "Weekdays at 9:00 AM"
SCHEDULE_WEEKLY = "{days} às {time}"                            # "Mondays at 9:00 AM"; days = WEEKDAY_PLURAL[dia]
WEEKDAY_PLURAL = ("Domingos", "Segundas", "Terças", "Quartas", "Quintas", "Sextas", "Sábados")  # 0 = domingo
SCHEDULE_CUSTOM = "Agenda personalizada"                        # "Custom schedule" (cron que nenhum preset nomeia)
SCHEDULE_INVALID = "Agenda inválida"                            # "Invalid schedule"
# Uma RRULE aceita que nenhum preset nomeia aparece crua (sem constante), como no Orca.

SCHEDULE_REFUSAL_CLI = "Gatilho de automação inválido: {raw}."   # "Invalid automation trigger: <raw>."
SCHEDULE_REFUSAL_RPC = "Gatilho de automação inválido."          # "Invalid automation trigger." (sem a CLI)
SCHEDULE_DROP_PREFIX = 'Tire o prefixo "RRULE:".'                # 'Drop the "RRULE:" prefix.'
SCHEDULE_PART_UNSUPPORTED = 'A parte "{part}" da RRULE não é aceita.'  # 'RRULE part "<p>" is not supported.'
SCHEDULE_NO_START_END = (
    "As agendas se repetem até serem removidas, então DTSTART, UNTIL e COUNT não são aceitos."
)
SCHEDULE_ONE_TIME_HINT = "Para um run único, use --once --by <horário ISO> (só bots)."  # TH oneTimeRun, só na CLI
SCHEDULE_FORMS = (
    'uma expressão cron de 5 campos como "*/10 * * * *" (a cada 10 minutos), ou uma RRULE de '
    "FREQ=HOURLY com BYMINUTE, FREQ=DAILY com BYHOUR e BYMINUTE, ou FREQ=WEEKLY com BYDAY, BYHOUR e BYMINUTE"
)
SCHEDULE_PRESET_FORMS = "hourly, daily, weekdays, weekly"         # TH extraForms, só na CLI: "{presets}, {forms}"
SCHEDULE_USE = "Use {forms}."
TIMEZONE_UNKNOWN = 'Fuso horário desconhecido "{tz}"; use um nome IANA como America/Sao_Paulo.'
# "Unknown time zone "<tz>"; use an IANA name like America/New_York." (adaptado: exemplo local)

TRIGGER_AND_SCHEDULE = "Use --trigger ou --schedule, não os dois."
TRIGGER_MISSING = "Falta --trigger."                              # "Missing required --trigger"
TRIGGER_MANUAL = (
    "Automações só manuais ainda não são aceitas. Crie uma automação agendada com --disabled e "
    "rode-a com `maestro automations run <id>` quando precisar."
)
TIME_ONLY_PRESETS = "--time só pode ser usado com os presets de gatilho"
DAY_ONLY_WEEKLY = "--day só pode ser usado com o preset weekly"
TIME_NOT_HOURLY = (
    '--time não pode ser usado com o preset hourly; use um gatilho cron como "30 * * * *" '
    "para escolher o minuto"
)
DAY_RANGE = "--day precisa ser um inteiro de 0 a 6"
TIME_FORMAT = "--time precisa usar o formato HH:MM"
TIME_VALID = "--time precisa ser um horário válido de 24 horas"
TIME_DAY_NEED_TRIGGER = "--{flag} precisa de --trigger ou --schedule"   # flag: time | day
TIME_DAY_NEED_SCHEDULE = "--time e --day precisam de uma agenda"       # edit com --trigger none

UNTITLED = "Automação sem nome"                                  # G 2.1 'Untitled automation'
NAME_MISSING = "Falta --name."                                   # C 3.1 'Missing required --name'
PROMPT_BLANK = "--prompt precisa de um texto que não seja só espaços"  # 'requires non-whitespace text'
ID_TWICE = "Passe o id na posição ou com --id, não os dois."
FLAG_NO_VALUE = "--{flag} não aceita valor"                      # once, enabled, disabled, reuse-session, fresh-session
ENABLED_AND_DISABLED = "Use --enabled ou --disabled, não os dois."
REUSE_AND_FRESH = "Use --reuse-session ou --fresh-session, não os dois."
POSITIVE_INT = "--{flag} precisa de um inteiro positivo"         # missed-run-grace-minutes, precheck-timeout, limit
NON_NEGATIVE_INT = "--{flag} precisa de um inteiro maior ou igual a zero"  # the grace of the screen: 0 is "Sem tolerância"
PRECHECK_TIMEOUT_MAX = "--precheck-timeout precisa ser no máximo 600 segundos"
PRECHECK_NEEDS_COMMAND = "--precheck precisa de um comando"
PRECHECK_TIMEOUT_NEEDS_PRECHECK = "--precheck-timeout precisa de --precheck"
# RPC (automation.create/update/show/delete/runNow/cancelRun/runs):
RPC_NAME_MISSING = "Falta o nome da automação."                  # 'Missing automation name'
RPC_PROMPT_MISSING = "Falta o prompt da automação."              # 'Missing automation prompt'
RPC_TRIGGER_MISSING = "Falta o gatilho."                         # 'Missing trigger'
RPC_START_MISSING = "Falta o horário de início do gatilho."      # 'Missing trigger start time'
AUTOMATIONS_OFF = "As automações estão desligadas nesta instância do Maestro."
AUTOMATIONS_UNAVAILABLE = "As automações não estão disponíveis agora."
RPC_UPDATES_MISSING = "Faltam as mudanças da automação."
RPC_ID_MISSING = "Falta o id da automação."                      # 'Missing automation id'
RPC_PRECHECK_TIMEOUT_LARGE = "O prazo do precheck é grande demais."  # 'Precheck timeout is too large'
AUTOMATION_NOT_FOUND = "Automação não encontrada."               # 'Automation not found.'
RUN_NOT_FOUND = "Run de automação não encontrado."               # 'Automation run not found.'
RUN_ID_NEEDS_AUTOMATION = "Um id de run precisa do id da automação."  # 'A run id requires an automation id.'
NEEDS_SCHEDULE_OR_EVENT = "Uma automação precisa de uma agenda ou de um evento para começar."

BY_NEEDS_ONCE = "--by precisa de --once"
BY_IN_FUTURE = "--by precisa ser um horário no futuro"
BY_FORMAT = "--by precisa ser uma data e hora, como 2026-11-06T17:00:00-03:00"  # adaptado: fuso de exemplo local
NEED_BOT = "--runs-in, --results-to, --on e --once precisam de --bot"
ONCE_ONLY_BOTS = "Só automações de bot rodam uma vez."
ONCE_NOT_SCHEDULE = "Uma automação que roda uma vez começa num evento ou no horário do --by, não numa agenda."
ONCE_NEEDS_START = "Uma automação que roda uma vez precisa de um evento (--on) ou de um horário (--by)."
ONCE_BY_AFTER_MADE = "Uma automação que roda uma vez precisa de um horário --by depois de quando foi criada."
ONCE_BY_WITHIN_YEAR = "--by precisa estar dentro de um ano."

PRECHECK_TIMED_OUT = "O comando de checagem passou do prazo depois de {seconds} s."  # 'Precheck timed out after <N>s.'
PRECHECK_FAILED = "O comando de checagem falhou: {error}"                            # 'Precheck failed: <erro>'
PRECHECK_EXIT = "O comando de checagem saiu com o código {code}."                    # 'Precheck exited with code <c>.'
PRECHECK_EXIT_UNKNOWN = "desconhecido"                                    # o {code} quando não há código
PRECHECK_DID_NOT_EXIT = "O comando de checagem não terminou em {seconds} s."         # precheckDidNotExit

UNEVALUABLE_SCHEDULE = "O Maestro não conseguiu avaliar esta automação e pulou a ocorrência."  # unevaluableSchedule
MISSED_GRACE_WINDOW = (
    "Este run já tinha passado da tolerância a run perdido quando o Maestro olhou de novo."
)  # missedGraceWindow: 'This run was past its missed-run grace window when Orca next checked.'
EARLIER_RUN_QUEUED = (
    "Um run agendado anterior ainda esperava para começar, então o Maestro pulou este."
)  # earlierRunQueued

SERVICE_STOPPED = "O Maestro parou antes de esta automação começar."   # 'Orca stopped before this automation could launch.'
AUTOMATION_REMOVED = "A automação foi removida antes de começar."      # cancelamento calado; não é gravado no run
AUTOMATION_CHANGED = "A automação mudou antes de este run começar."    # automationChanged
DESTINATION_CHANGED = "O destino da automação mudou antes de este run começar."  # destinationChanged
RUN_CHANGED = "O run mudou antes de o agente dele começar."            # 'The run changed before its agent could launch.'
CHAT_DID_NOT_TAKE_RUN = "O chat do agente não recebeu este run em {seconds} s."  # chatDidNotTakeRun (120)
LAUNCH_WITHDRAWN = "Este run já tinha falhado ao começar, então o Maestro o retirou."
# 'This run had already failed to start, so Orca withdrew it.'

BOTS_OFF = "Os bots estão desligados nas Preferências, então o Maestro pulou este run."  # botsOff
BOT_MISSING = "O bot desta automação não existe mais."                 # botMissing
BOT_PAUSED = "{bot} está pausado, então o Maestro pulou este run."      # botPaused
BOT_FOLDER_MISSING = "A pasta do bot não está mais disponível."         # botFolderMissing
BOT_CHAT_GONE = (
    '{bot} não tem um chat chat:{id} que receba correio, então escolha um que '
    '`maestro bot chats --bot "{bot}"` liste.'
)  # botChatGone
HOME_CHAT_REFUSED = "A conversa principal do bot não aceitou o pedido."         # "The bot's Chat did not take the prompt."
RUN_TITLE = "{name} run {number}"                                       # L 1.1; título da conversa nova do run
MEMORY_SOURCE = "Automação {name}"                                      # L 1.4 memorySource "Automation <name>" (spec 4.5)

RUN_CANCELLED = "Cancelado antes de o Maestro vê-lo terminar."          # runCancelled
RUN_STILL_STARTING = "Este run ainda está começando. Cancele-o quando ele tiver começado."

STRANDED_BEFORE_LAUNCH = "O Maestro parou antes de este run começar."   # 'Orca stopped before this run could launch.'
STRANDED_BEFORE_STARTED = (
    "O Maestro parou antes de este run informar que o agente dele começou."
)  # 'Orca stopped before this run reported that its agent started.'
STRANDED_BEFORE_RESULT = "O Maestro parou antes de este run informar o resultado."  # spec 8.1 (agentd também caiu)
RESTART_UNCONFIRMED = (
    "{agent} não conseguiu confirmar este run depois que o Maestro reiniciou. Abra a conversa dele "
    "antes de rodar de novo."
)  # '... Open its workspace before running again.' (adaptado: o Maestro não tem workspace de run)
OBSERVE_TIMED_OUT = "{agent} não informou um resultado em 6 horas. Abra o chat antes de rodar de novo."
OBSERVE_STOPPED_REPORTING = (
    "{agent} parou de informar o resultado deste run. Abra o chat antes de rodar de novo."
)  # "<Agent> stopped reporting this run's result. Open the chat before running again."

UNAVAILABLE_REMOVED = (
    "A mensagem deste run foi removida do chat antes de ser enviada, então nenhum resultado foi enviado."
)
UNAVAILABLE_EDITED = (
    "A mensagem deste run foi editada no chat antes de ser enviada, então nenhum resultado foi enviado."
)
ANSWERED_TOGETHER = (
    "A mensagem deste run foi respondida junto com outra mensagem, então o resultado dele não foi postado."
)  # shared; o run fica completed
UNAVAILABLE_UNATTRIBUTED = (
    "O Maestro não conseguiu saber qual resposta do chat era a deste run, então nenhum resultado foi enviado."
)
UNAVAILABLE_UNREAD = (
    "O Maestro não conseguiu ler como o turno deste run terminou, então nenhum resultado foi enviado."
)
WATCH_STOPPED = "O Maestro parou de acompanhar este run antes de ele informar a conclusão."
# 'Orca stopped watching this run before it reported completion.'

RESULT_MESSAGE = 'Resultado de "{automation}":\n\n{message}'           # letBotReact: mensagem nova no Home Chat
TURN_ENDED_UNFINISHED = "O turno do bot terminou sem concluir ({outcome})."  # outcome: código em inglês
RESULT_TO_CHAT_FAILED = "O resultado não pôde ser enviado à conversa principal do bot."
# "The result couldn't be sent to the bot's Chat."
RESULT_NOTE_FAILED = "O resultado não pôde ser adicionado à conversa principal do bot."
# "The result couldn't be added to the bot's Chat."



def result_words(message: str) -> str:
    """The words of a `RESULT_MESSAGE`, without its heading."""
    _, heading, words = message.partition('":\n\n')
    return words if heading else message


RESULT_VERB = {"finished": "terminou", "couldNotFinish": "não conseguiu terminar"}
RESULT_NOTE_TEXT = "{name} {verb}: {line}"      # line = primeira linha não vazia do resultado
RESULT_NOTE_TEXT_BARE = "{name} {verb}"         # quando o resultado é vazio
RESULTS_HEAD_ONE = (
    "[Desde sua última mensagem: 1 resultado de automação chegou neste chat. "
    "Você não o viu; o usuário o viu como nota."
)  # adaptado: concordância do singular (o Orca diz "them"/"notes" também para 1)
RESULTS_HEAD_MANY = (
    "[Desde sua última mensagem: {count} resultados de automação chegaram neste chat. "
    "Você não os viu; o usuário os viu como notas."
)
RESULTS_EARLIER = "+{count} resultados anteriores"   # '+N earlier results' (o Orca não tem singular)
RESULTS_LINE = "- {time}, {name}, {verb}: {result}"  # result: espaços juntados, cortado em 400 com "…"
RESULTS_CLOSE = "]"

DEADLINE_PROMPT = (
    "{prompt}\n\n[Maestro: o prazo {by} chegou antes do evento que você esperava. "
    "Este é o único run da wait.]"
)  # wait com --on que venceu o --by
REMINDER_PROMPT = (
    "{prompt}\n\n[Maestro: agora é {by}, o horário em que pediram que você agisse. Este é o único run.]"
)  # lembrete: --once --by sem --on

RUN_ALREADY_SENT = "Este run já foi enviado de novo."            # 'This run was already sent again.'
SEND_AGAIN_NOT_FOUND = "Este chat não tem este run para enviar de novo."
# decisão do Claude: o Orca só devolve o código run_not_found

NOTICE_TITLE = "{bot} não conseguiu terminar"                     # "{{bot}} couldn't finish"
NOTICE_TURN_ENDED = '"{automation}" terminou antes de concluir.'  # '"{{automation}}" ended before it finished.'
NOTICE_FOLDER_MISSING = '"{automation}" não começou porque a pasta do bot sumiu.'
NOTICE_NOT_STARTED = '"{automation}" não começou.'                # sessionRefused e passo estourado

RUN_STATUS_LABEL = {
    "pending": "Na fila",
    "dispatching": "Começando",
    "dispatched": "Iniciado",
    "completed": "Concluído",
    "skipped_precheck": "Pulado pelo precheck",
    "skipped_missed": "Pulado",
    "skipped_unavailable": "Indisponível",
    "skipped_needs_interactive_auth": "Precisa de credenciais",
    "dispatch_failed": "Falhou",
}  # Queued, Starting, Launched, Done, Precheck skipped, Skipped, Unavailable, Needs credentials, Failed
RUN_NEVER = "Nunca"                                               # formatAutomationDateTime vazio

PROJECT_GONE = "O projeto desta automação não está mais registrado."          # spec 4.6
PROMPT_UNCONFIRMED = "{agent} não conseguiu confirmar o prompt deste run. Abra o chat antes de rodar de novo."
# "<Agent> could not confirm this run's prompt. Open the chat before running again."
AGENT_NO_COMPLETION = "O agente da automação não informou a conclusão."        # agentNoCompletion
AGENT_INTERRUPTED = "O agente foi interrompido antes de terminar este run."    # agentInterrupted

NOT_WITH_BOT = "--{flag} não pode ser usado com --bot"            # repo, workspace, reuse-session, fresh-session
RUNS_IN_VALUES = "--runs-in precisa ser new, chat ou chat:<id>"
RESULTS_TO_VALUES = "--results-to precisa ser chat ou none"       # adaptado: sem thread, channel: e linear:
MODEL_NEEDS_NEW = (
    "Um run num chat continua no modelo desse chat, então --model e --effort precisam de --runs-in new."
)  # "A run in a chat continues on that chat's agent, so --agent, --model and --effort need --runs-in new." (adaptado: sem --agent)
ITEM_NEEDS_BOT = "--item vai com --bot: um item do próprio bot"
BOT_GONE_ON_EDIT = "O bot desta automação sumiu."                 # 'The bot this automation runs as is gone.'
BOT_ONLY_FLAGS = "--runs-in e --results-to valem só para a automação de um bot"
# '--runs-in, --results-to, --agent, --model and --effort apply only to a bot's automation' (adaptado: a
# automação de projeto aceita --model e --effort, spec 4.6)
NO_MOVE_BOT_PROJECT = "Uma automação não pode passar de bot para projeto nem de projeto para bot."
BOT_OWN_SETUP = "Uma automação de bot roda com o agente, a sessão e a pasta do próprio bot."
REPO_AND_WORKSPACE = "Use --repo ou --workspace, não os dois."
NEEDS_REPO_OR_WORKSPACE = "A automação precisa de --repo ou --workspace."
WORKSPACE_OTHER_REPO = "A worktree escolhida é de outro projeto."  # 'Selected workspace belongs to a different repo.'
# Reaproveitados, sem cópia: bots.texts.REQUEST_BOT_NOT_FOUND ("Não há bot chamado {ref}."),
# o texto de bots desligados de bots/service.py:67, items_texts.BOT_REPO_UNKNOWN e BOT_SELECTOR_UNKNOWN.

FLAG_NOT_IN_MAESTRO = "--{flag} não existe no Maestro."
FLAG_HINT_AGENT = " O agente é sempre o Claude; use --model e --effort."           # provider, agent, extra-agent-args
FLAG_HINT_HOST = " O Maestro roda só neste computador."                           # host, project, project-host-setup, source-context, environment, pairing-code
FLAG_HINT_WORKSPACE = " Uma automação de projeto roda no projeto ou numa worktree que já existe."  # workspace-mode, base-branch, setup

BOT_OWN_AUTOMATIONS_ONLY = "Um bot só cria e altera as próprias automações."      # decisão 18 (literal da spec)
# LOOK_AROUND_REFUSAL and TIDY_UP_REFUSAL (decisão 19) moved to the texts of the routines in milestone 51; they
# are re-exported here, the same objects (the top of the file).
NO_MOVE_BETWEEN_BOTS = "Uma automação não pode passar de um bot para outro."   # decisão do Claude (o Orca não tem a troca)
SAVED_CARD_CREATED = "Automação criada: {name}"      # o cartão "Automação salva" do chat de quem criou (RA L 4)
SAVED_CARD_UPDATED = "Automação alterada: {name}"

ON_NEEDS_EVENT = "--on precisa de um evento, como github.ci_failed"              # '--on needs an event, such as slack.mentioned'
ON_NONE_WITH_EVENTS = "--on none não pode ser combinado com eventos"
ON_WITH_TRIGGER = (
    "--on inicia um run a cada evento, então tire o --trigger; para ter também uma agenda, crie uma "
    "segunda automação com --trigger."
)
ON_NO_HEAD = '--on precisa de um evento como github.ci_failed, não "{spec}".'
ON_UNKNOWN_EVENT = (
    'Evento desconhecido "{head}". Rode `maestro automations trigger-options` para ver os eventos de cada fonte.'
)
ON_FILTER_NO_EQUALS = 'Filtro desconhecido "{word}" em --on "{spec}". Os filtros se escrevem chave=valor.'
ON_FILTER_UNKNOWN = (
    'Filtro desconhecido "{written}" em --on "{spec}". Use in=, contains=, subject=, from=, except=, label= ou run=.'
)
ON_ONE_VALUE = '--on "{spec}" precisa de um valor para {known}=.'
ON_IN_EMPTY = '--on "{spec}" precisa que in= liste lugares, separados por vírgula.'
ON_LABEL_ONLY = '--on "{spec}": label= é só para github.labeled.'
ON_LABEL_EMPTY = '--on "{spec}" precisa que label= nomeie um rótulo.'
ON_FROM_EMPTY = '--on "{spec}" precisa que from= liste pessoas, separadas por vírgula.'
ON_FROM_ME = (
    '--on "{spec}": from=me é só para github.pr_opened. O bot trabalha como você, então seus próprios '
    "pushes, comentários e revisões nunca o iniciam."
)
ON_EXCEPT_EMPTY = '--on "{spec}" precisa que except= liste pessoas, separadas por vírgula.'
ON_EXCEPT_ME = '--on "{spec}": except= aceita outras pessoas (@nome ou o id delas), não me.'
ON_RUN_ONLY = '--on "{spec}": run= é só para github.workflow_finished.'
ON_RUN_ID_NEEDS_IN = '--on "{spec}": run=<id> precisa de in= com o único repositório do run; ou dê o link dele.'
ON_RUN_LINK = '--on "{spec}": run= aceita o link do run, https://github.com/<owner>/<repo>/actions/runs/<id>.'
ON_RUN_ATTEMPTS = (
    '--on "{spec}": dê o link do run sem /attempts/: a wait ouve a próxima tentativa que terminar e casar com o filtro dela.'
)
ON_RUN_OTHER_REPO = '--on "{spec}": o run está em {named}; deixe o in= de fora, o link nomeia o repositório dele.'
ON_ONLY_BOTS = "Só automações de bot podem começar em eventos."
ON_TOO_MANY = "Uma automação pode ter no máximo 20 eventos."
ON_UNKNOWN = "Evento desconhecido: {source}.{event}"
ON_NEEDS_ID = "Cada gatilho de evento precisa do próprio id."
ON_OWN_ONLY_PR_OPENED = "Seus próprios eventos só podem iniciar github.pr_opened, não {source}.{event}."
ON_FILTERS_TOO_LONG = "Os filtros do gatilho {source}.{event} são longos demais."

ON_NEEDS_TARGET = (
    "Maestro only watches a named GitHub pull request, issue or workflow run. "
    "Use subject=owner/repo#number or run= for a supported event: {events}."
)
NO_GITHUB_REFUSAL = (
    "{bot} não tem conector do GitHub, então {events} nunca o iniciaria. Ele não tem conectores, "
    "então só pode começar numa agenda ou uma vez num horário (`--once --by`)."
)

TRIGGER_OPTIONS_HEAD = '"Você", abaixo, é o dono do bot.'          # '"You" below is the bot\'s owner.'
TRIGGER_OPTIONS_GITHUB_BOT = "github: nenhum destes inicia {bot}, que não tem conector do GitHub: {events}"
# adaptado: sem "(`orca bot connectors --offer github` shows its owner a Connect card)"
TRIGGER_OPTIONS_GITHUB_NO_BOT = "github: nenhum destes inicia um bot, porque nenhum bot tem conector do GitHub: {events}"
# adaptado: sem --bot o Orca lista todos os eventos com filtros; aqui todo bot está sem GitHub (decisão 1)
TRIGGER_OPTIONS_TIME = (
    "Além destes, só um horário inicia uma automação: `--trigger` para uma agenda, ou `--once --by "
    '<horário ISO>` sozinho para um lembrete único ("daqui a 10 minutos"). Para um evento que não está '
    "listado, diga ao seu dono em vez de consultá-lo numa agenda. Esta lista cresce conforme o Maestro é "
    "atualizado: rode isto de novo antes de dizer que um evento não pode iniciar uma automação."
)  # adaptado: "as connectors and Orca update" -> "conforme o Maestro é atualizado"
TRIGGER_OPTIONS_RUN_GETS = (
    "Um run recebe o seu prompt e depois o evento: a fonte, o tipo e a hora dele; depois, citados, "
    "quem o fez, onde, um link e o texto."
)  # adaptado: sem Slack, sem --results-to thread e `bot reply`, sem a referência de campos por fonte
SOURCE_VALUES = "--source precisa ser github"                      # adaptado: o Orca aceita 6 fontes

WATCH_PR_NEEDS_BOT = "watch-pr precisa de --bot <nome>"
WATCH_PR_INVALID = (
    "watch-pr aceita um pull request: owner/repo#123 ou o link https://github.com/owner/repo/pull/123 dele"
)
WATCH_PR_FOR_INVALID = "--for aceita uma duração como 45m, 2h ou 1h30m, até um ano"
WATCH_PR_BY_AND_FOR = "Use --by ou --for, não os dois"
WATCH_PR_NAME = "PR {pr}"                                          # nome padrão
WATCH_PR_PROMPT = (
    "Pull request {pr}: seja um evento ou o prazo que acordou você, leia-o de novo com gh (estado, "
    "mergeable, checagens, threads de revisão sem resolução), depois diga do que ele precisa a seguir."
)  # sem --prompt
WATCH_PR_DEADLINE_LINE = (
    "Se o Maestro disser que o prazo chegou primeiro, nenhum evento veio a tempo: leia {pr} de novo "
    "com gh (estado, mergeable, checagens) antes de agir."
)  # com --prompt: "{prompt}\n\n" + esta linha

WORKFLOW_WAIT_RECIPE = (
    "Para esperar um run do GitHub Actions, confira antes se o trigger-options lista "
    "github.workflow_finished; senão, ofereça um lembrete só com prazo, sem prometer vigiar a conclusão. "
    'Escolha o filtro antes de salvar; para só falhas use contains="[conclusion=failure]". Dispare com '
    "`gh workflow run <workflow> -R github.com/<owner/repo> --ref <ref>` e use o link exato do run quando "
    "houver. Se o disparo der certo sem link, relate que nenhuma wait foi criada e peça o link exato; "
    "recupere-o só a partir de uma entrada única já passada nesse disparo e mostrada no run-name dele, "
    "usando `gh run list -R github.com/<owner/repo>` com uma busca completa da janela do disparo. Zero, "
    "vários ou resultados incompletos significam nenhuma wait; nunca escolha o run mais recente nem "
    "dispare de novo para obter um link. Para o repositório nomeado pelo link exato do run, guarde o ID "
    "do run e o ID imutável do repositório de `gh api --hostname github.com repos/<owner>/<repo> --jq "
    '"{id,full_name}"` e o ref de repositório do GitHub da regra salva, não um repositório deduzido da '
    "sua pasta ou de outro checkout. Monte primeiro a regra --on completa: use github.workflow_finished "
    "run=<link> sem contains= para qualquer resultado, ou acrescente o contains= escolhido antes de "
    'salvar. Salve `maestro automations create --bot <seu nome> --name "Run <id>" --once --by <término '
    'esperado mais uma margem> --on "<regra completa escolhida>" --prompt "<ID do run, ID imutável do '
    'repositório, a regra --on completa exata e instruções para o prazo>"`, usando essa regra escolhida; '
    "guarde o ID da wait devolvido e confira que o ref de repositório salvo nomeia esse mesmo ID de "
    "repositório; se a identidade não puder ser conferida, mantenha a wait e relate a incerteza. Se "
    "salvar falhar, relate que nenhuma wait foi criada; não diga que está vigiando. Para a única checagem "
    "depois de salvar, resolva esse mesmo ID de repositório com `gh api --hostname github.com "
    "repositories/<repo-id> --jq .full_name`, depois rode `gh run view <id> -R github.com/<nome devolvido "
    "para esse ID de repositório> --json status,conclusion`. Só se o status for completed e o filtro salvo "
    "comprovadamente casar, relate isso e remova esse ID de wait salvo com `maestro automations remove "
    "<wait-id>`: sem filtro contains, toda conclusão completed casa; um filtro que é exatamente "
    "[conclusion=<valor>] casa com essa conclusão sem diferenciar maiúsculas. Uma conclusão que não casa "
    "(por exemplo success numa wait só de falhas), um run incompleto, um erro de consulta ou de leitura, "
    "ou uma conclusão filtrada ausente ou desconhecida mantém a wait e o prazo dela, para que uma nova "
    "execução que case ainda possa disparar antes do prazo. Para qualquer outro texto de contains=, "
    "mantenha a wait: status e conclusion não reproduzem o texto completo do evento, então não relate uma "
    "conclusão que casa nem a remova por essa checagem. O prompt salvo precisa preservar os IDs do run e "
    "do repositório e a regra --on exata, inclusive se o contains= está ausente ou é literal: relate um "
    "evento que casa quando ele acordar a wait; se o prazo a acordar, use a mesma checagem e o mesmo "
    "filtro no repositório e diga que o prazo venceu sem uma conclusão confirmada que case, quando não "
    "casar ou houver incerteza. Uma vez salva, ela acorda numa conclusão que casa ou no prazo; acordar "
    "no prazo não prova que o filtro casou."
)

HELP_GROUP = "as automações: agendas, waits e lembretes de bots e de projetos"   # decisão do Claude
HELP = {
    "list": "lista as automações",                                   # 'List scheduled Orca automations'
    "show": "mostra uma automação",
    "create": "cria uma automação agendada",
    "watch-pr": "espera um pull request até o próximo passo dele",    # 'Wait on a pull request until its next step is due'
    "edit": "edita uma automação",
    "trigger-options": "lista os eventos em que a automação de um bot pode começar",
    "remove": "remove uma automação e o histórico de runs dela",     # alias delete
    "run": "roda uma automação agora",
    "cancel-run": "cancela um run que o Maestro ainda mostra rodando",
    "runs": "lista o histórico de runs",
}

USAGE = {
    "list": "maestro automations list [--json]",
    "show": "maestro automations show <id> [--json]",
    "create": (
        'maestro automations create --name <nome> (--trigger <preset|cron|rrule> | --on "<source>.<event> ..."... '
        "| --once --by <horário> com --bot) --prompt <texto> ([--repo <projeto>|--workspace <worktree>] "
        "[--model <id>] [--effort <nível>] [--reuse-session|--fresh-session] | --bot <nome> [--model <id>] "
        "[--effort <nível>] [--runs-in new|chat|chat:<id>] [--results-to chat|none] [--once [--by <horário>]] "
        "[--item <n>]) [--precheck <comando>] [--json]"
    ),
    "watch-pr": (
        "maestro automations watch-pr <owner/repo#n> --bot <nome> [--by <horário> | --for <duração>] "
        "[--prompt <texto>] [--name <nome>] [--model <id>] [--effort <nível>] [--runs-in new|chat|chat:<id>] "
        "[--results-to chat|none] [--json]"
    ),
    "edit": (
        "maestro automations edit <id> [--name <nome>] [--prompt <texto>] [--trigger <preset|cron|rrule|none>] "
        '[--on "<source>.<event> ..."|none]... [--model <id>] [--effort <nível>] [--runs-in new|chat|chat:<id>] '
        "[--results-to chat|none] [--once [--by <horário>]] [--json]"
    ),
    "trigger-options": "maestro automations trigger-options [--bot <nome>] [--source github] [--json]",
    "remove": "maestro automations remove <id> [--json]",
    "run": "maestro automations run <id> [--json]",
    "cancel-run": "maestro automations cancel-run <id-da-automação> --run <id-do-run> [--json]",
    "runs": "maestro automations runs [--id <id-da-automação>] [--limit <n>] [--cursor <cursor>] [--json]",
}
# adaptado (todos): sem --provider, --agent, --setup, --project, --host, --project-host-setup,
# --extra-agent-args; --results-to só chat|none; o edit lista também as flags que o Orca só aceita.

FLAG_HELP = {
    "id": "o id completo da automação (o UUID que `maestro automations list` imprime)",
    "name": "o nome da automação",
    "prompt": "o texto que cada run manda ao agente",
    "trigger": "a agenda: um preset (hourly, daily, weekdays, weekly), uma expressão cron de 5 campos ou uma RRULE; no edit, none tira a agenda",
    "schedule": "o mesmo que --trigger",
    "time": "o horário HH:MM dos presets daily, weekdays e weekly (padrão 09:00)",
    "day": "o dia do preset weekly, de 0 (domingo) a 6 (padrão 1, segunda)",
    "timezone": "uma zona IANA para os horários da agenda (padrão: o relógio deste computador)",
    "precheck": 'um comando que roda antes de cada run agendado: saída 0 segue, qualquer outra pula o run; no edit, "" o remove',
    "precheck-timeout": "o limite do precheck em segundos (padrão 60, máximo 600)",
    "enabled": "liga a automação",
    "disabled": "desliga (pausa) a automação",
    "missed-run-grace-minutes": "quantos minutos de atraso um run agendado ainda pode ter para rodar (padrão 720)",
    "reuse-session": "só automação de projeto: manda os runs seguintes à última conversa da automação",
    "fresh-session": "só automação de projeto: uma conversa nova a cada run (desliga --reuse-session)",
    "repo": "o projeto registrado onde a automação roda (`maestro repo list` lista)",
    "workspace": "uma worktree de um projeto registrado onde a automação roda",
    "model": "o modelo dos runs (numa automação de bot, só com --runs-in new)",
    "effort": "o raciocínio dos runs (numa automação de bot, só com --runs-in new)",
    "bot": "o bot que roda a automação (nome ou id)",
    "runs-in": "onde roda o run de um bot: new (uma conversa nova a cada run), chat (o Home Chat) ou chat:<id> (esse chat)",
    "results-to": "para onde vai o resultado do run de um bot: chat (padrão) ou none",
    "on": 'um evento que inicia um run, como "github.ci_failed subject=<owner/repo#n>" (repetível, só bots); no edit, none tira todos',
    "once": "só bots: uma wait, que roda uma única vez e depois é apagada",
    "by": "com --once: o horário ISO, com fuso, em que ela roda se nenhum evento vier antes",
    "item": "só bots: liga a automação ao seu item n",
    "run": "o id do run a cancelar",
    "limit": "quantos runs numa página (1 a 100)",
    "cursor": "o cursor da página seguinte, como a página anterior o imprimiu",
    "source": "só esta fonte (github)",
    "pr": "o pull request: owner/repo#n ou o link https://github.com/owner/repo/pull/n",
    "for": "por quanto tempo esperar, como 45m, 2h ou 1h30m (até um ano; padrão 2h)",
}

NOTES = {
    "create": [
        # SP:70, adaptado: "the host's local time" -> o relógio deste computador
        "--trigger aceita um preset: hourly, daily, weekdays ou weekly (--time HH:MM, padrão 09:00; --day 0-6 "
        "no weekly, padrão 1 = segunda), por exemplo --trigger daily --time 08:30. Ou uma expressão cron de 5 "
        'campos, por exemplo --trigger "*/10 * * * *" (a cada 10 minutos) ou "0 9 * * 1-5" (dias úteis às '
        "9:00). Ou uma RRULE: FREQ=HOURLY com BYMINUTE (FREQ=HOURLY;BYMINUTE=15), FREQ=DAILY com BYHOUR e "
        "BYMINUTE (FREQ=DAILY;BYHOUR=9;BYMINUTE=0) ou FREQ=WEEKLY com BYDAY, BYHOUR e BYMINUTE "
        "(FREQ=WEEKLY;BYDAY=MO,WE;BYHOUR=9;BYMINUTE=0), sem o prefixo RRULE:, DTSTART, UNTIL nem COUNT. Os "
        "horários são os do relógio deste computador, a menos que --timezone nomeie uma zona.",
        # TRIGGER_REPEATS_NOTE
        "Um gatilho sempre se repete; para um run único, use --once --by <horário ISO> (só bots) em vez de uma agenda.",
        # SP:72 e SP:76, adaptado: projeto registrado no lugar da worktree do Orca; sem worktree nova por run
        "Sem --repo nem --workspace, uma automação de projeto roda no projeto registrado (ou na worktree "
        "dele) da pasta atual, quando ela é de um. --repo roda na pasta do projeto; --workspace, numa "
        "worktree ligada a ele.",
        "Use --precheck para rodar um comando só antes dos runs agendados; saída 0 segue, qualquer outra "
        "saída, erro ou estouro de prazo pula o run.",
        "Use --precheck-timeout <segundos> para mudar o limite (padrão 60 segundos). Os runs pulados aparecem "
        "no histórico de runs do Maestro e em maestro automations runs --id <id-da-automação> como "
        "skipped_precheck.",
        "O Rodar agora do Maestro e o maestro automations run pulam o precheck de propósito, para você testar "
        "ou passar por cima da condição agendada.",
        # SP:80, adaptado: a conversa do Maestro no lugar da sessão viva do workspace
        "Use --reuse-session só em automação de projeto, para mandar os runs seguintes à última conversa da "
        "automação enquanto ela existir (na fila dela, se estiver ocupada). Use --fresh-session para desligar "
        "o reaproveitamento.",
        # SP:81, adaptado: sem grupos, thread, channel: e linear:
        "Use --bot <nome> para rodar como um bot, na pasta dele e com o agente dele; --repo, --workspace e o "
        "reaproveitamento de sessão não valem. --runs-in new (padrão) começa uma conversa nova a cada run, "
        "exceto que uma automação feita num chat que não é o Home Chat do bot roda nesse chat, para os "
        "resultados chegarem a quem pediu ali (num chat que uma automação abriu não: ali vale new, e uma "
        "espera roda no Home Chat); chat continua o Home Chat do bot; chat:<id> (de `maestro bot "
        "chats`) continua esse chat, e um run falha se ele foi fechado. --results-to diz para onde vai o "
        "resultado: chat (o padrão) ou none; mantenha o padrão a menos que peçam outro. Com --runs-in new e "
        "chat, o resultado abre um turno no Home Chat para o bot reagir (na tela dá para desligar, e aí chega "
        "como nota); um run que não termina deixa só a nota.",
        # SP:82, adaptado: sem os filtros e a referência de Slack e Linear
        'Use --on "<source>.<event> [in=<lugar>,<lugar>] [subject=<um>] [contains="<texto>"] [from=<pessoas>] '
        '[except=<pessoas>]" (repetível, só bots) para iniciar um run a cada vez que o evento acontecer, seja '
        "quem for que o faça (from= restringe a algumas pessoas, por @nome ou id, e except= deixa algumas de "
        "fora); ele toma o lugar de --trigger, e os dois juntos são recusados (faça duas automações para uma "
        "agenda e para eventos). `maestro automations trigger-options` lista os eventos.",
        # SP:83, adaptado: só --model e --effort; a frase sobre projeto é da spec 4.6
        "Use --model <id> [--effort <nível>] (só bots, com --runs-in new) para rodar a automação de um bot "
        "num modelo diferente do do bot; ela mantém a pasta, a memória e os resultados do bot. Use isso em "
        "vez de uma automação de projeto quando o trabalho de um bot precisa de outro modelo. Numa automação "
        "de projeto, --model e --effort escolhem o modelo dos runs; sem eles vale o padrão das Preferências.",
        "Use --item <n> (só bots) para ligar a automação ao seu item n, para o item mostrar o que vai acordar "
        "você por ele.",
        # SP:85, adaptado: sem thread do Slack, channel:, linear: e thread
        "Use --once (só bots) para uma wait: ela roda uma única vez, no primeiro evento de --on que casar, e "
        "depois é apagada. Acrescente --by <horário ISO> para rodá-la também nesse horário se nenhum evento "
        "vier antes; o prompt do run então diz que o prazo chegou. Sem --by ela só roda se o evento "
        "acontecer, e termina sem rodar depois de 30 dias. Com --runs-in chat ou sem alvo de run, uma wait "
        "roda no chat que a criou (ou no Home Chat do bot, se foi criada em outro lugar ou se esse chat "
        "estiver fechado quando ela disparar) e relata ali. Com --by e sem --on, ela é um lembrete único.",
    ],
    "watch-pr": [
        # SP:121, adaptado: sem a variante de nuvem antiga (ci_passed e ci_failed)
        "Uma wait --once (veja `maestro automations create --help`) em github.ci_finished, pr_conflicted, "
        "pr_merged, pr_closed, review, review_comment e comment desse pull request. Ela roda uma vez, no "
        "primeiro deles, e depois é apagada; para continuar vigiando, rode watch-pr de novo.",
        "Ela também roda no prazo se nada vier antes: 2 horas depois de criada, a menos que --by <horário "
        "ISO> ou --for <duração> (45m, 2h, 1h30m, até um ano) diga outra coisa. Esse run é avisado de que o "
        "prazo chegou e de que deve ler o pull request de novo antes de agir.",
        "Com --runs-in chat ou sem alvo de run, a wait fica no chat do bot que a criou e cai no Home Chat do "
        "bot se precisar.",
        'O nome padrão é "PR <owner/repo#n>". Sem --prompt, o run lê o pull request e diz do que ele precisa '
        "a seguir.",
    ],
    "edit": [
        "--on substitui os eventos da automação de um bot; --on none os remove. --trigger none remove a "
        "agenda e deixa os eventos.",
        "--runs-in e --results-to mudam onde a automação de um bot roda e para onde vão os resultados, como "
        "no create; a automação mantém o id e o histórico de runs.",
        # SP:162, adaptado: sem --agent (ver "Fora deste apêndice")
        "--model e --effort mudam o modelo próprio da automação de um bot; um deles sozinho mantém o outro. "
        "--model bot volta ao modelo do bot.",  # decisão do Claude: substitui o --agent bot do Orca
        'Sem --precheck, o precheck salvo e o prazo dele ficam; passe só --precheck-timeout para mudar o '
        'prazo do comando salvo, ou --precheck "" para remover o precheck.',
    ],
    "trigger-options": [
        "Use --bot para ver o que pode iniciar as automações desse bot.",
        # "Use --bot to see which sources that bot's connectors let it start on." (adaptado: sem conectores)
    ],
    "run": [
        "Use o UUID completo da automação, de maestro automations list; prefixos encurtados não são aceitos.",
        "Como o Rodar agora do Maestro, isto inicia um run à mão sem rodar o precheck; os prechecks só "
        "barram os runs agendados.",
        # adaptado: "may not have a workspace or terminal yet" -> conversa
        "Um run na fila ou começando já foi aceito, mas pode ainda não ter uma conversa. Use maestro "
        "automations runs --id <id-da-automação> para acompanhar.",
    ],
    "cancel-run": [
        # adaptado: "close its chat or terminal" -> chat
        "Marca um run já iniciado (dispatched) como falho, para ele não contar mais como rodando; por "
        "exemplo, um que um reinício do Maestro deixou preso. Um run ainda começando é recusado até ter "
        "começado. Isto não para um agente que ainda está trabalhando; para isso, feche o chat dele.",
        "Um run que já terminou fica como está.",
    ],
    "runs": [
        # decisão 17: sem páginas que encolhem
        "Sem --limit nem --cursor, lê o histórico inteiro.",
        "Com --limit ou --cursor, imprime uma página (os mais novos primeiro, até 100 runs) e o nextCursor "
        "dela; passe-o como --cursor para a página seguinte.",
    ],
}

EXAMPLES = {
    "create": [
        'maestro automations create --name "Revisão diária" --trigger daily --prompt "Revise as mudanças abertas" --repo meu-projeto',
        'maestro automations create --name "Triagem dos dias úteis" --trigger "0 9 * * 1-5" --prompt "Faça a triagem das issues" --repo meu-projeto',
        'maestro automations create --name "Revisão de PR" --trigger hourly --precheck "gh pr list --json number -q .[0].number" --prompt "Revise os PRs pedidos" --repo meu-projeto',
        'maestro automations create --name "Pausa para alongar" --bot ranger --once --by <agora mais 10 minutos, como AAAA-MM-DDTHH:MM:SS±HH:MM> --prompt "Me lembre de alongar"',
    ],
    "watch-pr": [
        'maestro automations watch-pr owner/repo#482 --bot ranger --prompt "Corrija o que falhar, depois diga quando estiver pronto para o merge"',
        "maestro automations watch-pr https://github.com/owner/repo/pull/482 --bot ranger --for 45m",
    ],
    "edit": [
        "maestro automations edit 2f9e... --disabled",
        'maestro automations edit --id 2f9e... --trigger "30 * * * *" --json',
        "maestro automations edit 2f9e... --runs-in chat --results-to none",
    ],
}
# adaptado: os exemplos do Orca com --provider codex, Slack, canais e --extra-agent-args saíram; os que
# ficaram trocam --provider pelo --repo do Maestro.

# list
LIST_EMPTY = "Nenhuma automação encontrada."
LIST_HEAD = "{id}  {name}  {agent}  {state}"                     # state: enabled | disabled | LIST_FIRED
LIST_FIRED = "fired (removida quando o run dela terminar)"       # 'fired (removed when its run finishes)'
WHEN_SCHEDULE = "{schedule}  próximo: {next}"                    # next em ISO
WHEN_ALSO_EVENTS_ONE = "  também em 1 evento"                    # '  also on <n> event(s)'
WHEN_ALSO_EVENTS_MANY = "  também em {count} eventos"
WHEN_EVENTS = "roda em eventos: {events}"                        # eventos unidos por "; "
WHEN_NEVER = "nunca roda"
ONCE_EVENT_ONLY = "roda uma vez, só num evento (termina sem rodar 30 dias depois de criada)"
ONCE_AT = "roda uma vez em {when}"                               # lembrete; when local
ONCE_EVENT_OR_BY = "roda uma vez, num evento ou em {by}, o que vier primeiro"  # by em ISO
ONCE_EVENTS_TAIL = ": {events}"                                  # depois de ONCE_* quando há eventos
RUNS_IN_CHAT = "runs in: chat:{id}"                              # + '  "{title}"' quando o chat tem título
# show (uma linha por campo, nesta ordem)
SHOW_ID = "id: {id}"
SHOW_NAME = "name: {name}"
SHOW_PROVIDER = "provider: {agent}"
SHOW_AGENT_CHAT = "agent: o do chat (um run continua o chat no agente dele)"
SHOW_AGENT_BOT = "agent: o do bot"
SHOW_AGENT_OWN = "agent: {agent} · {choices} (próprio)"          # choices: "<modelo> · effort <nível>"
SHOW_ENABLED = "enabled: {enabled}"                              # true | false
SHOW_RUNS_IN = "runs in: {runs_in}"                              # new | chat; ou RUNS_IN_CHAT
SHOW_ONCE = "once: {once}"                                       # ONCE_*
SHOW_SCHEDULE = "schedule: {schedule}"
SHOW_RRULE = "rrule: {rrule}"
SHOW_SCHEDULE_NONE = "schedule: none"
SHOW_SCHEDULE_NONE_EVENTS = "schedule: none (roda em eventos)"
SHOW_PRECHECK = "precheck: {command} (timeout {seconds}s)"
SHOW_PRECHECK_NONE = "precheck: none"
SHOW_NEXT_RUN = "nextRunAt: {next}"
SHOW_WORKSPACE_MODE = "workspaceMode: {mode}"                    # sempre existing no Maestro
SHOW_WORKSPACE = "workspaceId: {workspace}"                      # adaptado: a pasta (projeto ou worktree); "null" no bot
SHOW_REUSE = "reuseSession: {reuse}"
SHOW_PROMPT = "prompt: {prompt}"
# remove
REMOVED = "Automação {id} removida."
NOT_REMOVED = "Automação {id} não foi removida."
# run (primeira linha pelo status; status em inglês)
RUN_ACK = {
    "pending": "Run {id} na fila (pending).",
    "dispatching": "Run {id} aceito; o lançamento ainda está em andamento (dispatching).",
    "dispatched": "Run {id} iniciado (dispatched).",
    "completed": "Run {id} concluído.",
    "dispatch_failed": "Run {id} falhou (dispatch_failed).",
    "skipped": "Run {id} pulado ({status}).",                    # todos os skipped_*
    "other": "Run {id}: {status}.",
}
RUN_LINE_ID = "id: {id}"
RUN_LINE_AUTOMATION = "automationId: {id}"
RUN_LINE_TITLE = "title: {title}"
RUN_LINE_STATUS = "status: {status}"
RUN_LINE_TRIGGER = "trigger: {trigger}"
RUN_LINE_SCHEDULED = "scheduledFor: {at}"                        # ISO
RUN_LINE_PRECHECK = "precheck: {precheck}"                      # PRECHECK_OUTCOME
RUN_LINE_ERROR = "error: {error}"
RUN_FOLLOW_UP = "Acompanhe: maestro automations runs --id {id}"  # 'Follow up: orca automations runs --id <id>'
# runs (e cancel-run, que imprime o run neste formato)
RUNS_EMPTY = "Nenhum run de automação encontrado."
RUNS_HEAD = "{id}  {automation_id}  {status}  {trigger}  {scheduled_for}"   # + "\n{title}" + linhas opcionais
PRECHECK_OUTCOME_TIMED_OUT = "passou do prazo"                  # 'timed out'
PRECHECK_OUTCOME_ERROR = "erro"                                 # 'error'
PRECHECK_OUTCOME_EXIT = "saída {code}"                          # 'exit <n|unknown>'; code ou PRECHECK_EXIT_UNKNOWN
PRECHECK_OUTCOME_OUTPUT = "{outcome}; {output}"                 # output: stderr ou stdout, sem espaços nas pontas
RUNS_NEXT_PAGE = "\n\nPróxima página: --cursor {cursor}"         # 'Next page: --cursor <c>'
