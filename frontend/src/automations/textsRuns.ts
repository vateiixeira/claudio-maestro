// Texts of the history of the runs of an automation and of the page of one run (plan TX 5, RA U 6.4).

export const HISTORY_RUNS = '{count} execuções'
export const HISTORY_RUNS_ONE = '1 execução'
export const HISTORY_OK = '{count} deram certo'
export const HISTORY_OK_ONE = '1 deu certo'
export const HISTORY_OK_NONE = 'nenhuma deu certo'
export const HISTORY_COL_RUN = 'Execução'
export const HISTORY_COL_RESULT = 'Resultado' // Result
export const HISTORY_EMPTY = 'Nenhuma execução ainda. Use Rodar agora na automação para ver a primeira.' // No runs yet.
export const HISTORY_MORE = 'Carregar mais' // decision of the plan (paging by cursor)
export const RUN_TITLE = 'Execução {number}' // Run #{{number}}
export const RUN_RERUN = 'Rodar de novo' // Rerun
export const RUN_SCHEDULED_AT = 'Prevista para {time}' // Scheduled {{time}}
export const RUN_STARTED_AT = 'Começou {time}' // Started {{time}}
export const RUN_FAILED = 'A execução falhou.' // Run failed.
export const RUN_OUTPUT = 'Resposta' // Output
/** The bot answers `NO_REPLY` when a run found nothing worth telling. */
export const RUN_NOTHING_TO_TELL = 'Rodou e não achou nada para contar.'
export const RUN_NO_OUTPUT = 'Sem resposta guardada.' // No output.
export const RUN_OUTPUT_TRUNCATED = 'Resposta cortada em 8.000 caracteres.' // OUTPUT_LIMIT of the backend
export const RUN_PRECHECK = 'Comando de checagem'
export const RUN_PRECHECK_EXIT = 'Saiu com o código {code}' // precheckResult.exitCode
export const RUN_VIEW_CONVERSATION = 'Ver conversa' // View run
export const RUN_ANSWERED_IN_CHAT = 'Respondido na conversa do bot' // Answered in the bot’s conversation
export const RUN_NOT_FOUND = 'Esta execução não existe mais' // This run no longer exists
export const RUN_LATEST_OUTPUT = 'Última resposta guardada' // Latest saved output
export const HISTORY_COL_WHEN = 'Quando'
export const HISTORY_COL_WHY = 'Por quê'
export const HISTORY_RESULTS = 'Como terminaram'
export const RUN_PRECHECK_HELP = 'Roda antes da automação. Quando termina com erro, a execução é pulada.'
