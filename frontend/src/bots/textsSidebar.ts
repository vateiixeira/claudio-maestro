// Texts of the Bots section of the sidebar, from the appendix of the plan (`2026-12-10-orca-parte-3c-textos.md`, section 1).
// What `texts.ts` already holds (`ROW_PAUSED`, `ROW_NEEDS_YOU_*`, `ROW_REPLYING`, `ROW_WORKING`, `ROW_UNREAD`,
// `COLLAPSED_NEEDS_YOU`) is imported from there; `{var}` marks go through `fill`.

// 1.1 Header and "+" menu
export const SECTION_TITLE = 'Bots'
export const SECTION_EXPAND = 'Desdobrar Bots'
export const SECTION_COLLAPSE = 'Dobrar Bots'
// Screen readers only.
// The parts carry their own plural (see `SECTION_TOTAL_*`, `SECTION_UNREAD_*`, `ROW_NEEDS_YOU_*` and `ROW_WORKING`).
export const SECTION_SUMMARY = '{action}, {total}, {attention}, {unread}, {working}'
export const SECTION_TOTAL_ONE = '{count} bot'
export const SECTION_TOTAL_OTHER = '{count} bots'
export const SECTION_UNREAD_ONE = '{count} não lido'
export const SECTION_UNREAD_OTHER = '{count} não lidos'
export const SECTION_NEW_MENU = 'Novo bot'
export const SECTION_NEW_BOT = 'Novo bot'

// 1.2 Row of the bot
export const ROW_IDLE = 'Disponível'
export const ROW_READING = 'Lendo sua mensagem'
export const ROW_FOLD = 'Dobrar {name}'
export const ROW_UNFOLD = 'Desdobrar {name}'
export const ROW_RENAME_ARIA = 'Renomear {name}'
export const ROW_SHOW_OLDER = 'Mostrar {count} mais antigos'
export const ROW_HIDE_OLDER = 'Ocultar antigos'

// 1.3 Context menu and delete
export const MENU_RENAME = 'Renomear'
export const MENU_SETTINGS = 'Configurações do bot…'
export const MENU_PAUSE = 'Pausar bot'
export const MENU_RESUME = 'Retomar bot'
export const MENU_COPY_PATH = 'Copiar caminho'
export const MENU_PATH_COPIED = 'Caminho copiado'
export const MENU_MARK_READ = 'Marcar como lido'
export const MENU_MARK_UNREAD = 'Marcar como não lido'
export const MENU_MUTE = 'Silenciar notificações'
export const MENU_UNMUTE = 'Reativar notificações'
export const MENU_DELETE = 'Apagar bot'
export const DELETE_TITLE = 'Apagar {name}?'
export const DELETE_DESCRIPTION = 'A pasta continua em {path}, com a alma e a memória.'
export const DELETE_CONFIRM = 'Apagar bot'

// 1.4 Options
export const OPTIONS_TITLE = 'Opções dos bots'
export const OPTIONS_ACTIVE_FILTERS_ONE = 'Opções dos bots ({count} filtro ativo)'
export const OPTIONS_ACTIVE_FILTERS_OTHER = 'Opções dos bots ({count} filtros ativos)'
export const OPTIONS_SORT_BY = 'Ordenar por'
export const OPTIONS_SORT_MANUAL = 'Manual'
export const OPTIONS_SORT_ACTIVITY = 'Atividade'
export const OPTIONS_SORT_ACTIVITY_DESCRIPTION = 'Primeiro os bots que precisam de você, depois a atividade mais recente.'
export const OPTIONS_SORT_RECENT = 'Recentes'
export const OPTIONS_SORT_NAME = 'Nome'
export const OPTIONS_FILTERS = 'Filtros'
export const OPTIONS_HIDE_PAUSED = 'Ocultar bots pausados'
export const OPTIONS_ALL_HIDDEN = 'Todos os bots estão pausados e ocultos.'

// 1.5 Search
export const SEARCH_OPEN = 'Buscar bots'
export const SEARCH_LABEL = 'Buscar bots'
export const SEARCH_CLEAR = 'Limpar busca'
export const SEARCH_NO_MATCHES = 'Nenhum resultado'
export const SEARCH_MATCH_COUNT_ONE = '{count} resultado'
export const SEARCH_MATCH_COUNT_OTHER = '{count} resultados'
export const SEARCH_PAUSED_MATCHES_ONE = '{count} resultado pausado'
export const SEARCH_PAUSED_MATCHES_OTHER = '{count} resultados pausados'
export const SEARCH_SHOW = 'Mostrar'
export const SEARCH_ANNOUNCEMENT = '{matches}. {paused}'

// 1.6 Empty state
export const EMPTY_TITLE = 'Seu colega de IA'
export const EMPTY_SKIP = 'Pular'

// 1.7 Collapsed strip
export const COLLAPSED_WORKING = 'Trabalhando'

// 4. Chats of a bot (the same texts the page of the bot uses for the title of a chat)
export const CHATS_UNTITLED = 'Nova conversa'
export const CHATS_HOME = 'Conversa principal'

// Not in the appendix (decision of Claude): the "Mais ações" button of a bot row, the text that lists a bot's chats group
// to a screen reader and the "+N" of the folded strip.
export const ROW_MORE_ACTIONS = 'Ações de {name}'
export const ROW_CHATS = 'Conversas de {name}'
export const COLLAPSED_MORE = '{count} bots a mais'
export const ROW_RENAME_FIELD = 'Novo nome de {name}'
export const NOTICE_CLOSE = 'Fechar aviso'
