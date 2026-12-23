// Texts of the lines the chat of a bot draws on its own (section 4 of the appendix of the plan, `2026-12-10-orca-parte-3c-textos.md`)
// and the text of the paused composer (section 2). Each constant keeps the appendix name. `{var}` marks a value that `fill`
// (`./texts`) puts in. The item notes (4.5) arrive written by the backend (`NoticeItem.text`), so they have no constant here.

// 2. The composer of a paused bot
export const PAUSED_COMPOSER = 'Retome o bot para escrever.'

// The composer of a closed chat (an earlier Home Chat, opened from the list of chats)
export const CLOSED_COMPOSER = 'Conversa encerrada. Ela não recebe mais mensagens.'
// 4.1 Empty chat
export const CHAT_EMPTY_SUBTITLE = 'Pergunte qualquer coisa a {name}. Ele lembra do que importa de uma conversa para outra.'
// 4.2 First screen of a new bot
export const FIRST_AGENT = 'Claude'
export const FIRST_SUBTITLE = 'Seu novo bot, usa o {agent}'
export const FIRST_STEP_CREATE = 'Criar o bot'
export const FIRST_STEP_START = 'Iniciar o {agent}'
export const FIRST_STEP_REPLY = 'Primeira mensagem'
export const FIRST_FAILED = 'Não foi possível concluir a configuração'
export const FIRST_LOOK_READING = 'Conhecendo seu ambiente…'
export const FIRST_LOOK_READ = 'Conhecendo seu ambiente'
export const FIRST_NAMES_MORE = '{names} e mais {count}'
export const FIRST_PROJECTS_READING = 'Projetos: olhando o que você tem no Maestro…'
export const FIRST_PROJECTS_NONE = 'Nenhum projeto no Maestro ainda'
export const FIRST_PROJECTS_ONE = 'Encontrou 1 projeto: {names}'
export const FIRST_PROJECTS_OTHER = 'Encontrou {count} projetos: {names}'
export const FIRST_WORKSPACES_READING = 'Pastas de trabalho: olhando o que seus agentes estão fazendo…'
export const FIRST_WORKSPACES_NONE = 'Nenhuma pasta de trabalho com agente aberto'
export const FIRST_WORKSPACES_ONE = 'Pastas de trabalho: 1 com agente aberto'
export const FIRST_WORKSPACES_OTHER = 'Pastas de trabalho: {count} com agente aberto'
// 4.3 Kickoff line
export const KICKOFF_CREATED = 'Bot criado'
export const KICKOFF_AGAIN = '{name} começou a configuração de novo'

// 4.4 "Memória atualizada" card
export const MEMORY_CARD_TITLE = 'Memória atualizada'
export const MEMORY_CARD_ADDED_ONE = '{count} adicionado'
export const MEMORY_CARD_ADDED_OTHER = '{count} adicionados'
export const MEMORY_CARD_REMOVED_ONE = '{count} removido'
export const MEMORY_CARD_REMOVED_OTHER = '{count} removidos'
export const MEMORY_CARD_NOTES_ONE = '{count} nota alterada'
export const MEMORY_CARD_NOTES_OTHER = '{count} notas alteradas'
export const MEMORY_CARD_CHANGES_ONE = '{count} alteração'
export const MEMORY_CARD_CHANGES_OTHER = '{count} alterações'
export const MEMORY_CARD_ADDED = 'Adicionado'
export const MEMORY_CARD_REMOVED = 'Removido'
export const MEMORY_CARD_NOTE_CHANGED = 'Nota alterada'
export const MEMORY_CARD_INDEX_CHANGED = 'MEMORY.md alterado'

// 4.6 Request between bots
export const REQUEST_ASKED = 'Perguntou a'
export const REQUEST_HANDED_TO = 'Entregou a'
export const REQUEST_NOT_SENT_TO = 'Não enviado a'
export const REQUEST_PAUSED = '{bot} está pausado.'
export const REQUEST_BOTS_OFF = 'Os bots estão desligados.'
export const REQUEST_COULD_NOT_TAKE = '{bot} não conseguiu receber.'
export const REQUEST_MESSAGE_FROM = 'Mensagem de'

// 4.7 "Nada a relatar", context and queue
export const NOTHING_TO_REPORT = 'Nada a relatar'
export const CONTEXT_SOUL = 'Alma atualizada aplicada'
export const CONTEXT_MEMORY = 'Memória editada fora desta conversa'
export const QUEUED_LABEL = 'Na fila'

// 4.8 What a round of an automation brings to the Home Chat: what it said, and the permissions it waits for
export const ROUND_REPORT = 'Resultado de "{name}"'
export const ROUND_REPORT_OPEN_CHAT = 'Abrir a conversa'
export const ROUND_PROMPT_FROM = 'Da execução'
export const ROUND_ALREADY_ANSWERED = 'Já respondido'
