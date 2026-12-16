// Texts common to the screens of the routines of the bots (marco 53), from the appendix of the plan
// (`2026-12-16-orca-parte-4d-textos.md`, section 1). Each constant keeps the appendix name; `{var}` marks a value that `fill` puts in.

export const LOOK_AROUND = 'Look around'
export const TIDY_MEMORY = 'Arrumar memória'
export const MEMORY_UPKEEP = 'Manutenção da memória'
export const ROUTINE_OFF = 'Desligado'

export const LOOK_NOW = 'Olhar agora'
export const LOOKING = 'Olhando…'
export const TIDY_NOW = 'Arrumar agora'
export const TIDYING = 'Arrumando…'
export const MAESTRO_MUST_RUN = 'O Maestro precisa estar rodando neste computador.'

export const LOOKED_AT = 'Olhou {time}'
export const LOOKED_YESTERDAY = 'Olhou ontem {time}'
export const LOOKED_ON = 'Olhou {date}'

// The labels of the presets, the same as the backend's (`look_texts.LOOK_EVERY_LABELS`), for the selector.
export const LOOK_EVERY_LABELS = {
  'every-4h': 'A cada 4 horas, das 8h às 20h',
  'every-2h': 'A cada 2 horas, das 8h às 20h',
  'twice-daily': 'Duas vezes por dia, às 8h e às 13h',
  mornings: 'Toda manhã, às 8h',
}
// The short label.
export const LOOK_EVERY_SHORT = {
  'every-4h': 'A cada 4h',
  'every-2h': 'A cada 2h',
  'twice-daily': 'Duas vezes por dia',
  mornings: 'Manhãs',
}
// `everyText`
export const EVERY_TEXT = {
  'every-4h': 'das 8h às 20h, a cada 4 horas',
  'every-2h': 'das 8h às 20h, a cada 2 horas',
  'twice-daily': 'duas vezes por dia, às 8h e às 13h',
  mornings: 'toda manhã, às 8h',
}
export const EVERY_WEEKDAYS = 'dias úteis, {schedule}'

export const TIDY_EVERY_LABELS = {
  night: 'Toda noite, depois das 3h',
  week: 'Uma vez por semana, depois das 3h',
}
export const TIDY_EVERY_SHORT = { night: 'Toda noite', week: 'Toda semana' }
// The line of the settings and the fact of the row of the panel.
export const TIDY_LINE_NIGHT = 'Toda noite depois das 3h, ou assim que este computador acordar'
export const TIDY_LINE_WEEK = 'Uma vez por semana depois das 3h, ou assim que este computador acordar'
export const TIDY_LAST_SUFFIX = ' · última arrumação {when}'
export const TIDY_WHEN_TODAY = 'hoje'
export const TIDY_WHEN_YESTERDAY = 'ontem'
