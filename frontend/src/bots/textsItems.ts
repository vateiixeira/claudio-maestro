// Texts of the item screens (the lists in the Start tab, the item page, the Inbox and the workers), from the appendix of the
// plan (`2026-12-10-orca-parte-3d-textos.md`, sections 1 to 7). Each constant keeps the appendix name. `{var}` marks a value
// that `fill` (`./texts`) puts in; a plural is two constants, `_ONE` and `_OTHER`.
//
// `ITEMS_STALE_REASON` is the text of `STALE_CANCEL_REASON` in the backend (`bots/items_texts.py`): a test
// (`backend/tests/bots/test_items_texts_frontend.py`) reads this file and checks they are the same, so it stays a plain
// string literal on one line.

// The names of the statuses (appendix of the 48, `ITEM_STATUS_*`), which these screens use everywhere.
export const ITEM_STATUS_NEEDS_YOU = 'Espera você'
export const ITEM_STATUS_WORKING = 'Em andamento'
export const ITEM_STATUS_WAITING = 'Aguardando'
export const ITEM_STATUS_PLANNED = 'Planejado'
export const ITEM_STATUS_DONE = 'Feito'
export const ITEM_STATUS_CANCELED = 'Cancelado'

// What the 49 reuses from the appendix of the 48 (`2026-12-10-orca-parte-3c-textos.md`) and the 48 left out of the code. The ones the
// 48 did write (`ITEMS_ALL_CLEAR`, `PANEL_TAB_HOME`, `CHATS_HOME`, `NEEDS_TITLE` and the other `NEEDS_*`, `SETTINGS_STALE_*`) are in `textsPage.ts`
// and `textsSettings.ts`: import them from there.
export const ITEMS_LOADING = 'Carregando itens…'
export const ITEMS_READ_FAILED = 'Não foi possível ler os itens.'
export const ITEMS_READ_FAILED_STALE = 'Não foi possível atualizar os itens. Mostrando a última leitura.'
export const ITEMS_RETRY = 'Tentar de novo'
export const ITEMS_EMPTY_TITLE = 'Nenhum item ainda'
export const ITEMS_EMPTY_BODY = 'Quando {bot} assumir algo por você, aparece aqui com o que ele está fazendo e o que espera você.'
export const ITEMS_EMPTY_SHORT = 'Nenhum item ainda. Quando {bot} assumir algo, aparece aqui.'
export const NEEDS_SKIP = 'Pular'
export const NEEDS_WHERE_IT_RUNS = '{need}, abra onde foi pedido'
export const WORKER_STOP = 'Parar'
export const WORKER_STOP_NAMED = 'Parar {name}'
export const ITEM_NOTE_ANOTHER_AGENT = 'Outro agente'
export const NOTICE_ASKED_YOU = '{bot} perguntou a você'

// 1. Início: lista de itens

// 1.1 Grupos e vazios
export const ITEMS_GROUP_SNOOZED = 'Adiados'
export const ITEMS_GROUP_STALE = 'Parados'
export const ITEMS_GROUP_CLOSED = 'Fechados'
export const ITEMS_GROUP_NEW_ONE = '{count} novo'
export const ITEMS_GROUP_NEW_OTHER = '{count} novos'
export const ITEMS_GROUP_SHOW_MORE = 'Mostrar mais {count}'
export const ITEMS_GROUP_READ_FAILED = 'Não foi possível ler mais itens fechados.'
export const ITEMS_GROUP_READ_MORE_FAILED = 'Falha ao ler mais itens fechados'
export const ITEMS_EMPTY_NEEDS_YOU = 'Nenhum item espera você.'
export const ITEMS_EMPTY_FILTERED = 'Nenhum item com esses filtros.'
// 1.2 Filtro
export const ITEMS_FILTER_LABEL = 'Filtrar itens'
export const ITEMS_FILTER_SHORT = 'Filtrar'
export const ITEMS_FILTER_NEEDS_YOU = 'Só o que espera você'
export const ITEMS_FILTER_CLEAR = 'Limpar filtros'
export const ITEMS_FILTER_REMOVE = 'Remover o filtro {name}'
export const ITEM_CHAT_FALLBACK = 'Conversa'
// 1.3 Linha do item
export const ITEM_ROW_DONE = 'Marcar como feito'
export const ITEM_ROW_CANCEL = 'Cancelar item'
export const ITEM_ROW_SELECT = 'Selecionar {title}'
export const ITEM_ROW_UNSEEN = 'Novidade ainda não vista'
export const ITEM_ROW_STALE = 'Parado'

// 1.4 Seleção e "Mover para"
export const ITEMS_SELECTION_COUNT_ONE = '{count} selecionado'
export const ITEMS_SELECTION_COUNT_OTHER = '{count} selecionados'
export const ITEMS_SELECTION_MOVE_TO = 'Mover para'
export const ITEMS_SELECTION_MOVE_COUNT_ONE = 'Mover {count} item para'
export const ITEMS_SELECTION_MOVE_COUNT_OTHER = 'Mover {count} itens para'
export const ITEMS_SELECTION_CLEAR = 'Limpar seleção'

// 1.4b Segunda linha do item
export const ITEM_ROW_WAITS_FOR = 'Espera {what}'

// 1.5 Espera ("Espera o quê?")
export const ITEM_WAIT_MENU = 'Aguardando…'
export const ITEM_WAIT_TITLE = 'O que {title} está esperando?'
export const ITEM_WAIT_TITLE_MANY = 'O que {count} itens estão esperando?'
export const ITEM_WAIT_EXAMPLE = 'Ex.: a resposta do cliente'
export const ITEM_WAIT_PLACEHOLDER = 'Espera o quê?'
export const ITEM_WAIT_CANCEL = 'Cancelar'
export const ITEM_WAIT_CONFIRM = 'Mover para Aguardando'
export const ITEM_WAIT_CARD_TITLE = 'Esperando por'

// 1.6 Itens parados
export const ITEMS_STALE_CANCEL_ALL = 'Cancelar todos ({count})'
export const ITEMS_STALE_CONFIRM_TITLE_ONE = 'Cancelar 1 item parado?'
export const ITEMS_STALE_CONFIRM_TITLE_OTHER = 'Cancelar {count} itens parados?'
export const ITEMS_STALE_CONFIRM_BODY_ONE = 'O bot é avisado na hora, com o motivo “{reason}” O item vai para Fechados.'
export const ITEMS_STALE_CONFIRM_BODY_OTHER = 'O bot é avisado na hora, com o motivo “{reason}” Os itens vão para Fechados.'
export const ITEMS_STALE_CONFIRM_ONE = 'Cancelar 1 item'
export const ITEMS_STALE_CONFIRM_OTHER = 'Cancelar {count} itens'
export const ITEMS_STALE_KEEP_ONE = 'Manter item'
export const ITEMS_STALE_KEEP_OTHER = 'Manter itens'
export const ITEMS_STALE_REASON = 'Sem atividade há {count} dias.'

// 1.7 Avisos do que foi feito, com "Desfazer"
export const ITEM_NOTICE_UNDO = 'Desfazer'
export const ITEM_NOTICE_DONE_ONE = 'Item {number} marcado como feito.'
export const ITEM_NOTICE_DONE_OTHER = '{count} itens marcados como feitos.'
export const ITEM_NOTICE_CANCELED_ONE = 'Item {number} cancelado.'
export const ITEM_NOTICE_CANCELED_OTHER = '{count} itens cancelados.'
export const ITEM_NOTICE_MOVED_ONE = 'Item {number} movido para {status}.'
export const ITEM_NOTICE_MOVED_OTHER = '{count} itens movidos para {status}.'
export const ITEM_NOTICE_SNOOZED_ONE = 'Item {number} adiado até {when}.'
export const ITEM_NOTICE_SNOOZED_OTHER = '{count} itens adiados até {when}.'
export const ITEM_NOTICE_BACK_ONE = 'Item {number} de volta à lista.'
export const ITEM_NOTICE_BACK_OTHER = '{count} itens de volta à lista.'
export const ITEM_NOTICE_STALE_ONE = 'Item parado {number} cancelado. O bot foi avisado.'
export const ITEM_NOTICE_STALE_OTHER = '{count} itens parados cancelados. O bot foi avisado.'
export const ITEM_NOTICE_QUESTION_IN_ACTIVITY = 'O item voltou a esperar você. A pergunta do bot está na Atividade.'

// 2. Adiar
export const SNOOZE_MENU = 'Adiar'
export const SNOOZE_LATER = 'Mais tarde hoje'
export const SNOOZE_TOMORROW = 'Amanhã'
export const SNOOZE_MONDAY = 'Segunda'
export const SNOOZE_WEEK = 'Em uma semana'
export const SNOOZE_IN_HOURS = 'Em {count} horas'
export const SNOOZE_PICK = 'Escolher horário…'
export const SNOOZE_PICK_TITLE = 'Adiar até'
export const SNOOZE_TIME = 'Horário'
export const SNOOZE_BACK = 'Voltar'
export const SNOOZE_CUSTOM = 'Horário personalizado'
export const SNOOZE_UNTIL = 'Adiado até {when}'
export const SNOOZE_ROW_UNTIL = 'até {when}'
export const SNOOZE_UNSNOOZE = 'Trazer de volta'
// 3. Página do item

// 3.1 Navegação e cabeçalho
export const ITEM_VIEW_PREVIOUS = 'Item anterior'
export const ITEM_VIEW_NEXT = 'Próximo item'
export const ITEM_VIEW_PLACE_OF = '{index} de {total}'
export const ITEM_VIEW_PLACE = '{index} / {total}'
export const ITEM_VIEW_NAVIGATION = 'Item {index} de {total}'
export const ITEM_VIEW_SHOWN = 'Item {index} de {total}: {title}'
export const ITEM_VIEW_FIRST = 'Primeiro item'
export const ITEM_VIEW_LAST = 'Último item'
export const ITEM_VIEW_LOADING_NEXT = 'Carregando o próximo item'
export const ITEM_VIEW_LOADING = 'Carregando o item…'
export const ITEM_VIEW_DELETED = 'Este item foi apagado.'
export const ITEM_VIEW_SINCE = 'há {time}'
export const ITEM_VIEW_SHOW_MORE = 'Mostrar mais'
export const ITEM_VIEW_SHOW_LESS = 'Mostrar menos'
export const ITEM_VIEW_DONE_NOTE = 'Feito:'
export const ITEM_VIEW_CANCELED_NOTE = 'Cancelado:'

// 3.2 Campos e links
export const ITEM_FIELD_CHAT = 'Conversa'
export const ITEM_FIELD_DONE_MEANS = 'Feito quando'
export const ITEM_CHAT_DELETED = 'A conversa original foi apagada. Abrir a conversa principal.'
export const ITEM_VIEW_LINKS = 'Links'
export const ITEM_VIEW_MORE_LINKS_ONE = 'Mais {count} link'
export const ITEM_VIEW_MORE_LINKS_OTHER = 'Mais {count} links'
export const ITEM_LINK_PR = 'PR #{number}'
export const ITEM_LINK_FILE_OUTSIDE = '{path} não está num projeto do Maestro'
export const ITEM_LINK_FILE_IS_FOLDER = '{path} é uma pasta'

// 3.3 Atividade
export const ITEM_ACTIVITY_TITLE = 'Atividade'
export const ITEM_ACTIVITY_SHOW_EARLIER = 'Mostrar anteriores'
export const ITEM_ACTIVITY_YOU = 'Você'
export const ITEM_ACTIVITY_MAESTRO = 'Maestro'
export const ITEM_ACTIVITY_MADE = 'adicionou este item'
export const ITEM_ACTIVITY_MADE_NEEDS_YOU = 'adicionou este item, que espera você'
export const ITEM_ACTIVITY_MOVED = 'moveu este item para {status}'
export const ITEM_ACTIVITY_DONE = 'marcou este item como feito'
export const ITEM_ACTIVITY_CANCELED = 'cancelou este item'
export const ITEM_ACTIVITY_REOPENED = 'reabriu este item'
export const ITEM_ACTIVITY_CHANGED_TITLE = 'alterou o título'
export const ITEM_ACTIVITY_CHANGED_DESCRIPTION = 'alterou a descrição'
export const ITEM_ACTIVITY_CHANGED_DONE_MEANS = 'alterou o “Feito quando”'
export const ITEM_ACTIVITY_LINKED = 'vinculou {links}'
export const ITEM_ACTIVITY_SNOOZED = 'adiou este item até {when}'
export const ITEM_ACTIVITY_SNOOZED_BARE = 'adiou este item'
export const ITEM_ACTIVITY_UNSNOOZED = 'trouxe este item de volta'
export const ITEM_ACTIVITY_SNOOZE_ENDED = 'Voltou do adiamento antes da hora'
export const ITEM_ACTIVITY_NO_COMMENTS = 'Ainda sem comentários.'
export const ITEM_ACTIVITY_NOT_SENT = 'Não enviado.'
export const ITEM_ACTIVITY_RETRY = 'Tentar de novo'
export const ITEM_ACTIVITY_DISCARD = 'Descartar'
export const ITEM_ACTIVITY_COMMENT_LABEL = '{name}, {time}'
export const ITEM_ACTIVITY_REPLYING_TO = 'Respondendo a: {question}. Ir para a pergunta'

// 4. Perguntas e ações rápidas
export const ITEM_ASK_RECOMMENDED = 'Recomendada'
export const ITEM_ASK_SUGGESTED = 'Sugerida'
export const ITEM_ASK_OTHER = 'Outra…'
export const ITEM_ASK_YOUR_ANSWER = 'Sua resposta…'
export const ITEM_ASK_OTHER_LABEL = 'Outra resposta'
export const ITEM_ASK_OTHER_TO_BOX = 'Shift+Enter leva a resposta para a caixa de comentário, onde dá para anexar arquivos'
export const ITEM_ASK_SEND_OTHER = 'Enviar resposta'
export const ITEM_ASK_NEXT = 'Próxima'
export const ITEM_ASK_SEND = 'Enviar'
export const ITEM_ASK_SENDING = 'Enviando…'
export const ITEM_ASK_ANSWERED = 'Respondida'
export const ITEM_ASK_ANSWERED_COUNT = '{count} de {total} respondidas'
export const ITEM_ASK_SKIPPED = 'Pulada'
export const ITEM_ASK_CHANGE = 'Alterar'
export const ITEM_ASK_CHANGE_ANSWER = '{question}: {answer}. Alterar resposta'
export const ITEM_ASK_NOT_SENT_YET = 'ainda não enviada'
// The same question as a card in the chat of the bot.
export const ITEM_ASK_CHAT_TITLE = 'Pergunta de {bot}'
export const ITEM_ASK_CHAT_OPEN = 'Abrir o item'
export const ITEM_ASK_CHAT_PAUSED = 'O bot está pausado. Retome-o para responder.'
export const ITEM_ASK_REPLACED = 'O bot fez uma pergunta nova. Leia e responda.'
export const ITEM_ASK_REPLACED_BY_NEWER = 'Substituída por uma pergunta mais nova'
export const ITEM_ASK_HELD_IMAGES_LIMIT = 'Suas respostas vão num só comentário, que aceita até {max} imagens. Envie antes as respostas guardadas até agora, ou tire algumas.'
export const ITEM_ASK_HELD_TEXT_LIMIT = 'Suas respostas vão num só comentário, que aceita até {max} caracteres. Encurte uma resposta e tente de novo.'

// 5. Comentários
export const ITEM_COMMENT_ADD = 'Escreva um comentário…'
export const ITEM_COMMENT_REPLY_OR_PICK = 'Responda ou escolha uma opção'
export const ITEM_COMMENT_REPLY_TO = 'Responder a {name}…'
export const ITEM_COMMENT_LABEL = 'Comentário'
export const ITEM_COMMENT_SUBMIT = 'Comentar'
export const ITEM_COMMENT_REPLYING_TO = 'Respondendo a:'
export const ITEM_COMMENT_HIDE_REPLYING = 'Ocultar'
export const ITEM_COMMENT_SHOW_QUESTION = 'Mostrar a pergunta'
export const ITEM_COMMENT_REPLYING_TO_SHOW = 'Respondendo a: {question}. Mostrar a pergunta'
export const ITEM_COMMENT_CHAT_DELETED = '{chat} foi apagado, então não dá para anexar arquivos aqui.'

// 6. Inbox
export const INBOX_ITEM_NEEDS_YOU = 'Espera você'
export const INBOX_ITEM_CONTEXT = '#{number}, {text}'
export const INBOX_OPEN_IN_BOT = 'Abrir no bot'
export const INBOX_ITEM_ARIA = '{bot}: item {number}, {title}'
export const INBOX_PANEL_ARIA = 'Item {number} de {bot}'
export const INBOX_PANEL_CLOSE = 'Fechar'

// 7. Despacho de workers

// 7.1 Linhas do worker na Atividade
export const DISPATCH_ACTIVITY_STARTED = 'Ajudante começou:'
export const DISPATCH_ACTIVITY_FINISHED = 'Ajudante terminou:'
export const DISPATCH_ACTIVITY_STOPPED = 'Ajudante parou:'
// 7.2 Chip e cartão do worker
export const DISPATCH_WORKER = 'Ajudante'
export const DISPATCH_DETAIL_AGENT = 'Agente'
export const DISPATCH_DETAIL_PROGRESS = 'Progresso'
export const DISPATCH_DETAIL_RESULT = 'Resultado'
export const DISPATCH_DETAIL_CHAT = 'Conversa'
export const DISPATCH_DETAIL_WORKSPACE = 'Pasta de trabalho'
export const DISPATCH_DETAIL_BRANCH = 'Branch'

// 7.3 Estado do worker (nome acessível do ícone)
export const DISPATCH_STATE_WORKING = 'Trabalhando'
export const DISPATCH_STATE_COMPLETED = 'Concluído'
export const DISPATCH_STATE_FAILED = 'Falhou'
export const DISPATCH_STATE_STOPPED = 'Parado'
export const DISPATCH_STATE_UNKNOWN = 'Estado desconhecido'
export const DISPATCH_STATE_MISSING = 'Sem registro'
