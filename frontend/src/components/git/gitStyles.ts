// Class strings of the Git panel. Dense on a desk, 44 px under a finger.
const focus = 'cursor-pointer focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default'

/** An action drawn as an icon at the end of a line. */
export const GIT_ICON = `flex size-7 shrink-0 items-center justify-center rounded-md text-fg-muted hover:bg-elevated hover:text-fg ${focus} disabled:opacity-50 pointer-coarse:size-11`
/** The same, for what loses work. */
export const GIT_ICON_DANGER = `flex size-7 shrink-0 items-center justify-center rounded-md text-diff-del-fg hover:bg-diff-del-bg ${focus} disabled:opacity-50 pointer-coarse:size-11`
/** A line that opens and closes what is below it. */
export const GIT_FOLD = `flex min-h-7 min-w-0 items-center gap-1.5 rounded text-left text-[0.8125rem] text-fg-muted enabled:hover:text-fg ${focus} pointer-coarse:min-h-11`
/** "Carregar mais", "Tentar novamente": a small action below a list or beside an error. */
export const GIT_MORE = `inline-flex min-h-7 items-center rounded-md px-2 text-[0.8125rem] text-fg-muted underline decoration-line-strong underline-offset-4 hover:text-fg ${focus} disabled:opacity-60 pointer-coarse:min-h-11`
/** Panel of a menu: beside its button on a desk, a sheet at the bottom of a phone (see `.menu-panel` in style.css). */
export const GIT_MENU = 'menu-panel absolute right-0 z-[60] flex flex-col rounded-lg border border-line-strong bg-panel p-1 shadow-2xl max-sm:fixed max-sm:inset-x-0 max-sm:top-auto max-sm:bottom-0 max-sm:w-full max-sm:max-w-none'
/** The search at the top of a menu of branches. */
export const GIT_MENU_SEARCH = 'h-9 w-full rounded-md border border-line-strong bg-surface px-2.5 text-sm text-fg placeholder:text-fg-subtle focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:h-11 pointer-coarse:text-base'
/** Media query of the phone, where a menu leaves its line and goes to the end of the page. */
export const PHONE = '(max-width: 639px)'
