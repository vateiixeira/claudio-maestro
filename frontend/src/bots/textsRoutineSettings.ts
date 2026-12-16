// The settings of the routines of a bot (Look around and the memory upkeep) and the review of the last tidy-up. The literals are the
// ones of the appendix `docs/superpowers/plans/2026-12-16-orca-parte-4d-textos.md`, section 4. `{name}` is filled by `fill`.

export const SCHEDULE_GROUP = 'Agenda'

// Look around
export const LOOK_LINE = '{every} · olhou {when}'
export const LOOK_ABOUT =
  'Lê os seus projetos e o GitHub pelo gh para sugerir próximos passos. Só lê; não pode postar nem mudar arquivos.'
export const LOOK_HOW_OFTEN = 'Com que frequência'
export const LOOK_PLAN_NOTE = 'Cada olhada usa o seu plano do Claude, como uma conversa curta.'
export const LOOK_WEEKDAYS = 'Só em dias úteis'
export const LOOK_FOCUS = 'Procurar por'
export const LOOK_FOCUS_PLACEHOLDER = 'PRs esperando por mim, itens parados, issues desta semana'
export const LOOK_FOCUS_HELP = 'Opcional. Deixe vazio para procurar qualquer coisa que espere por você.'
export const LOOK_LAST = 'Última olhada'
export const LOOK_LAST_LINE = '{when} · levou {minutes} min · {count} sugestões'
export const LOOK_LAST_LINE_ONE = '{when} · levou {minutes} min · 1 sugestão'
export const LOOK_FIRST_AT = 'Primeira olhada: {time}'
export const LOOK_FIRST_LATER = 'A primeira olhada vem algumas horas depois da sua primeira conversa.'

// Memory upkeep
export const TIDY_ABOUT =
  'Junta repetições, marca fatos que mudaram, guarda detalhes em arquivos de tópico e move linhas antigas para memory/archive.md. Só muda os arquivos de memória; não pode postar nem mexer nos projetos.'
export const TIDY_TURNED_OFF_LINE = 'Desligada depois de {count} arrumações seguidas com falha. Última: {error}'
export const TIDY_HOW_OFTEN = 'Com que frequência'
export const TIDY_HELP =
  'Se este computador estiver dormindo nessa hora, ela roda assim que ele acordar. Só depois de noites com conversas novas. Cada arrumação usa o seu plano do Claude, como uma conversa curta.'
export const TIDY_LAST = 'Última arrumação'
export const TIDY_LAST_LINE = '{when} · levou {minutes} min · {count} mudanças'
export const TIDY_LAST_LINE_ONE = '{when} · levou {minutes} min · 1 mudança'
export const TIDY_REVIEW = 'Revisar'
export const TIDY_NOT_YET = 'Ainda não. A primeira vem depois de uma noite com conversas novas.'
export const TIDY_NOW_FAILED = 'Não foi possível começar uma arrumação. Tente de novo.'

// Review of the last tidy-up
export const REVIEW_TITLE_NIGHT = 'Arrumação desta noite'
export const REVIEW_TITLE = 'Última arrumação'
export const REVIEW_SUBTITLE = '{date} · leu {count} conversas · levou {minutes} min'
export const REVIEW_SUBTITLE_ONE = '{date} · leu 1 conversa · levou {minutes} min'
export const REVIEW_LEARNED = 'Aprendido nas conversas'
export const REVIEW_TIDIED = 'Arrumado'
export const REVIEW_MERGED = 'Juntou {count} linhas repetidas'
export const REVIEW_MERGED_ONE = 'Juntou 1 linha repetida'
export const REVIEW_REPLACED = 'Marcou como substituído: {fact}'
export const REVIEW_FILED = 'Guardou {count} linhas em memory/{topic}.md'
export const REVIEW_FILED_ONE = 'Guardou 1 linha em memory/{topic}.md'
export const REVIEW_MOVED = 'Moveu {count} linhas antigas para memory/archive.md'
export const REVIEW_MOVED_ONE = 'Moveu 1 linha antiga para memory/archive.md'
export const REVIEW_UNDO_NOTE =
  'Desfazer devolve o MEMORY.md ao que era antes desta arrumação, tudo de uma vez. As cópias nos arquivos de tópico e no arquivo morto ficam.'
export const REVIEW_UNDONE = 'Desfeito: o MEMORY.md voltou ao que era antes desta arrumação.'
export const REVIEW_UNDO = 'Desfazer arrumação'
export const REVIEW_OPEN_HISTORY = 'Abrir o histórico'
export const REVIEW_DONE = 'Concluído'
export const REVIEW_UNDO_FAILED = 'Não foi possível desfazer a arrumação.'
