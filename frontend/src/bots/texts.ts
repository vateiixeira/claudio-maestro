// Texts of the bots screens, from the appendix of the plan (`2026-12-10-orca-parte-3c-textos.md`). Each constant keeps the
// appendix name. `{var}` marks a value that `fill` puts in.

/** Puts `values` in the `{name}` marks of `text`; a mark with no value stays as written. */
export function fill(text: string, values: Record<string, string | number>): string {
  return text.replace(/\{(\w+)\}/g, (mark, name: string) => (name in values ? String(values[name]) : mark))
}

// 1.2 Row of the bot and its second line
export const ROW_PAUSED = 'Pausado'
export const ROW_NEEDS_YOU_ONE = '{count} precisa de você'
export const ROW_NEEDS_YOU_OTHER = '{count} precisam de você'
export const ROW_REPLYING = 'Respondendo'
// Invariable: the same text for one and for many.
export const ROW_WORKING = '{count} trabalhando'
export const ROW_UNREAD = 'Não lido'

// 1.7 Collapsed strip: the name of the "needs you" state without a count
export const COLLAPSED_NEEDS_YOU = 'Precisa de você'

// 5. New bot: the picture and the background colors
export const NEW_PICTURE = 'Imagem'
export const NEW_PICTURE_MASCOT = 'Mascote {n} de {total}'
export const NEW_COLOR = 'Cor de fundo'
export const NEW_COLOR_SKY = 'Céu'
export const NEW_COLOR_WHITE = 'Branco'
export const NEW_COLOR_LAVENDER = 'Lavanda'
export const NEW_COLOR_PINK = 'Rosa'
export const NEW_COLOR_PEACH = 'Pêssego'
export const NEW_COLOR_BUTTER = 'Manteiga'
export const NEW_COLOR_SAGE = 'Sálvia'
export const NEW_COLOR_MINT = 'Menta'
export const NEW_COLOR_SLATE = 'Ardósia'
export const NEW_COLOR_GRAPHITE = 'Grafite'
export const NEW_COLOR_INK = 'Tinta'

// 11. Errors of the screen
export const ERR_BOT_GONE = 'Este bot foi apagado.'
