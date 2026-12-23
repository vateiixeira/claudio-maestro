// Class strings shared by the screens. Four buttons, and only four: the one that moves the task forward (ivory), the common
// one, the quiet one inside a line, and the one that destroys.
const focus = 'cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-50 pointer-coarse:min-h-11'
const box = 'inline-flex h-9 shrink-0 items-center justify-center gap-1.5 rounded-lg px-3.5 text-sm whitespace-nowrap no-underline'

export const BTN = `${box} border border-line-strong bg-transparent font-medium text-fg hover:bg-card ${focus}`
export const BTN_PRIMARY = `${box} border border-primary bg-primary font-semibold text-primary-fg hover:bg-primary-soft disabled:border-line disabled:bg-elevated disabled:text-fg-muted disabled:opacity-100 ${focus}`
export const BTN_QUIET = `${box} border-0 bg-transparent px-2.5 font-medium text-fg-muted hover:bg-card hover:text-fg ${focus}`
export const BTN_DANGER = `${box} border border-diff-del-fg/50 bg-transparent font-medium text-diff-del-fg hover:bg-diff-del-bg ${focus}`
/** A link inside a line of text. */
export const LINK = 'text-[0.8125rem] whitespace-nowrap text-fg-muted underline decoration-line-strong underline-offset-4 hover:text-fg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary'
export const ERROR = 'm-0 text-sm text-diff-del-fg'
/** Inputs and selects of a line of filters; a field of a form is `TextField`. */
export const FILTER_FIELD = 'h-9 min-w-0 rounded-lg border border-line-strong bg-panel px-3 text-sm text-fg placeholder:text-fg-subtle focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:h-11'
