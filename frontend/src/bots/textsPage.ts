// Texts of the bot's page and of its side panel, from sections 2 and 3 of the appendix of the plan
// (`2026-12-10-orca-parte-3c-textos.md`). Each constant keeps the appendix name. `{var}` marks a value that `fill` puts in.
// A text the appendix does not give is marked "decision" and goes into the appendix when the task is integrated.

// 1.2 Row of the bot (the panel header says the same)
export const ROW_IDLE = 'Disponível'

// 1.3 Menu of the bot
export const MENU_SETTINGS = 'Configurações do bot…'
export const MENU_PAUSE = 'Pausar bot'
export const MENU_RESUME = 'Retomar bot'
export const MENU_COPY_PATH = 'Copiar caminho'
export const MENU_PATH_COPIED = 'Caminho copiado'
export const ROW_RENAME_ARIA = 'Renomear {name}'

// 2. Page of the bot
export const TAB_HOME = 'Home'
export const TAB_HOME_DETAIL = 'Home: o chat principal do bot. A memória dele e os pedidos de outros bots chegam aqui.'
export const TAB_SIDE_DETAIL = 'Chat lateral: um assunto à parte com este bot.'
export const PILL_ARIA = 'Abrir a página de {name}'
export const PLUS_NEW_HOME_CHAT = 'Novo Home Chat'
export const PLUS_NEW_HOME_CHAT_HINT = 'começa do zero'
export const PLUS_SIDE_CHATS_WITH = 'Chats laterais com {name}'
export const PLUS_NEW_CHAT_WITH = 'Novo chat com {name}'
export const NEW_HOME_CHAT_TITLE = 'Começar um novo Home Chat?'
export const NEW_HOME_CHAT_DESCRIPTION = '{name} mantém a alma e a memória, mas não esta conversa.'
export const NEW_HOME_CHAT_CONFIRM = 'Começar do zero'
export const NEW_HOME_CHAT_DONT_ASK = 'Não perguntar de novo'
export const PAUSED_BANNER = 'Pausado. Nada roda por você até você reativar.'
export const PAUSED_RESUME = 'Retomar'

// 3.1 Tabs of the panel
export const PANEL_TAB_HOME = 'Início'
export const PANEL_TAB_CHATS = 'Conversas'
export const PANEL_SHOW_NEEDS_YOU_ONE = 'Mostrar painel, {count} precisa de você'
export const PANEL_SHOW_NEEDS_YOU_OTHER = 'Mostrar painel, {count} precisam de você'
// Decision: the appendix only gives the button that shows the panel with the count of what needs the person.
export const PANEL_SHOW = 'Mostrar painel'
export const PANEL_HIDE = 'Esconder painel'
export const PANEL_RESIZE = 'Redimensionar painel'
export const PANEL_RESIZE_HINT = 'Arraste para redimensionar, duplo clique volta ao padrão'

// 3.2 Home: header
export const PANEL_MORE = 'Mais'
export const PANEL_SETTINGS_TITLE = 'Configurações'
export const SETTINGS_EDIT_PICTURE = 'Editar imagem do bot'

// 3.3 Home: "Needs you" and the empty states
export const NEEDS_TITLE = 'Precisa de você'
export const NEEDS_PERMISSION = 'Permissão necessária'
export const NEEDS_PERMISSION_TOOL = 'Permissão, {tool}'
export const NEEDS_WAITING = 'Esperando você'
export const NEEDS_WORKER = 'Worker: {name}'
export const NEEDS_CHAT = 'Seu chat com {name}'
export const NEEDS_OPEN = 'Abrir'
export const NEEDS_ACTION_FOR = '{action}: {title}'
export const ITEMS_ALL_CLEAR = 'Nada precisa de você'

// 3.4 Tab "Conversas"
export const CHATS_SEARCH = 'Buscar chats e workers'
export const CHATS_NEW = 'Novo chat'
export const CHATS_UNTITLED = 'Novo chat'
export const CHATS_HOME = 'Conversa principal'
export const CHATS_KIND_SIDE = 'Chat lateral'
export const CHATS_CLOSED_ON = 'fechado em {date}'
export const CHATS_EMPTY = 'Os chats laterais aparecem aqui, cada um com os workers que inicia.'
export const CHATS_LOADING = 'Carregando chats…'
export const CHATS_READ_FAILED = 'Não foi possível ler os chats deste bot.'
export const CHATS_NO_MATCH = 'Nenhum chat ou worker encontrado.'
export const CHATS_SEARCH_RETRY = 'Tentar de novo'
export const CHATS_WORKERS = 'Workers'
export const CHATS_SHOW_MORE_WORKERS_ONE = 'Mostrar mais {count} worker'
export const CHATS_SHOW_MORE_WORKERS_OTHER = 'Mostrar mais {count} workers'
export const WORKER_NEEDS_YOU = 'Precisa de você'
export const WORKER_IDLE = 'Ocioso'
export const WORKER_FROM_CLOSED_CHAT = 'De chat fechado'
// Decision: the appendix has no label for the other states a worker of a chat shows (`GET .../chats` says `working`, `idle`,
// `out_of_contact`, `finished`, `failed`, `stopped`, `starting`, `unknown`).
export const WORKER_WORKING = 'Trabalhando'
export const WORKER_STARTING = 'Iniciando'
export const WORKER_FINISHED = 'Terminou'
export const WORKER_FAILED = 'Falhou'
export const WORKER_STOPPED = 'Parado'
export const WORKER_OUT_OF_CONTACT = 'Sem contato'
export const WORKER_UNKNOWN = 'Estado indisponível'
// Decision: the link that shows the closed chats (read only), and the one that hides them.
export const CHATS_SHOW_CLOSED = 'Fechados'
export const CHATS_HIDE_CLOSED = 'Ocultar fechados'
export const CHATS_CLOSED_TITLE = 'Chats fechados'

// 11. Errors of the screen
export const ERR_HOME_DID_NOT_LOAD = 'A Home do bot não carregou.'
export const ERR_BOTS_DISABLED = 'Os bots estão desligados em Preferências › Bots. Ative "Ativar bots" lá para criar ou usar um bot.'
export const ERR_GENERIC = 'Algo deu errado. Tente de novo.'

// Decision: the button that closes the notice of the screen.
export const NOTICE_DISMISS = 'Fechar aviso'
