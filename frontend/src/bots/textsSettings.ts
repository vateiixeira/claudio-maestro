// Texts of the settings of a bot and of Preferences → Bots, from sections 6 and 10 of the appendix of the plan
// (`2026-12-10-orca-parte-3c-textos.md`). Each constant keeps the appendix name. `{var}` marks a value that `fill` puts in.
// Already elsewhere, and not repeated here: `PANEL_SETTINGS_TITLE` and `SETTINGS_EDIT_PICTURE` (`textsPage.ts`),
// `SOUL_LEAVE_DESCRIPTION` (`textsSoul.ts`), `NEW_MODEL_LABEL`, `NEW_REASONING_LABEL`, `NEW_CHAT_DEFAULT` and
// `NEW_PROJECT_NONE` (`textsNew.ts`).

// 6. Settings of the bot
export const SETTINGS_CRUMB = 'Configurações do bot'
export const SETTINGS_BACK_TO_BOTS = 'Voltar para Bots'
export const SETTINGS_NAME = 'Nome do bot'
export const SETTINGS_PICTURE_CURRENT = 'Imagem atual'
export const SETTINGS_AGENT_GROUP = 'Agente'
export const SETTINGS_PROJECT = 'Projeto'
export const SETTINGS_PROJECT_DESCRIPTION = 'Onde o bot trabalha quando você não diz outro projeto.'
export const SETTINGS_MODEL = 'Modelo'
export const SETTINGS_MODEL_DESCRIPTION = 'Vale para as conversas do bot. Um modelo novo vale para conversas novas; a conversa principal continua com o atual.'
export const SETTINGS_PERMISSIONS = 'Permissões'
export const SETTINGS_PERMISSIONS_DESCRIPTION = 'Com o que as conversas novas começam. O que passar disso o bot pergunta na própria conversa.'
export const SETTINGS_PERMISSION_SAME = 'Igual às conversas'
export const SETTINGS_PERMISSION_SAME_DESCRIPTION = 'Começa como qualquer conversa nova, com a permissão que você usa no Maestro.'
export const SETTINGS_ACTIVE = 'Ativo'
export const SETTINGS_ACTIVE_DESCRIPTION = 'Desligado, o bot fica pausado: nada roda até você ligar de novo.'
export const SETTINGS_ITEMS_GROUP = 'Itens'
export const SETTINGS_STALE_TITLE = 'Marcar itens como parados depois de'
export const SETTINGS_STALE_DAYS = '{days} dias'
export const SETTINGS_STALE_NEVER = 'Nunca'
export const SETTINGS_SOUL_AND_MEMORY = 'Alma e memória'
export const SETTINGS_SOUL = 'Alma'
export const SETTINGS_MEMORY = 'Memória'
export const SETTINGS_SKILLS = 'Skills'
export const SETTINGS_NOTIFICATIONS = 'Notificações'
export const SETTINGS_MUTE = 'Silenciar notificações'
export const SETTINGS_MUTE_DESCRIPTION = 'Para de enviar avisos do sistema. A marca de não lido continua.'
export const SETTINGS_NOTIFY_NEEDS_PERMISSION = 'Precisa de permissão'
export const SETTINGS_NOTIFY_NEEDS_PERMISSION_DESCRIPTION = 'Quando o bot ou um ajudante pede sua aprovação.'
export const SETTINGS_NOTIFY_TASK_COMPLETE = 'Tarefa concluída'
export const SETTINGS_NOTIFY_TASK_COMPLETE_DESCRIPTION = 'Quando uma conversa, uma automação ou um ajudante termina.'
export const SETTINGS_NOTIFY_COULD_NOT_FINISH = 'Não conseguiu terminar'
export const SETTINGS_NOTIFY_COULD_NOT_FINISH_DESCRIPTION = 'Quando uma execução de automação ou um ajudante falha.'
export const SETTINGS_DELETE = 'Apagar bot…'

// 10. Preferences → Bots
export const PREFS_TITLE = 'Bots'
export const PREFS_DESCRIPTION = 'Seu colega de IA, com nome e memória.'
export const PREFS_ENABLE = 'Ativar bots'
export const PREFS_ENABLE_DESCRIPTION = 'Mostra os bots neste computador e deixa que eles recebam mensagens. Desligar esconde os bots; as pastas, a memória e as conversas continuam onde estão.'
export const PREFS_ASK_NEW_HOME_CHAT = 'Perguntar antes de uma nova conversa principal'
export const PREFS_ASK_NEW_HOME_CHAT_DESCRIPTION = 'Pede confirmação antes de trocar a conversa que o bot carrega por uma nova.'
export const PREFS_STATE_ACTIVE = 'Ativo'
export const PREFS_STATE_PAUSED = 'Pausado'
// Decision: the appendix keeps this one for the empty list.
export const PREFS_EMPTY = 'Nenhum bot ainda.'
