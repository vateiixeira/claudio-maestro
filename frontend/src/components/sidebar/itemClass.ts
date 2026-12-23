import { waitsForYou, type NeedsYouFields } from '../../conversation/needsYou'
import type { Session } from '../../types/api'

/** Classes of a sidebar entry; `active` marks the page being shown. */
export function sidebarItemClass(active: boolean): string[] {
  return [
    'flex min-h-[34px] pointer-coarse:min-h-11 items-center gap-2.5 rounded-lg px-2.5 no-underline hover:bg-card',
    active ? 'bg-card text-fg' : 'text-fg-muted hover:text-fg',
  ]
}

/** Classes of a conversation nested under its project: smaller, dimmer unless it needs you or is running. */
export function sidebarNestedItemClass(active: boolean, prominent: boolean): string[] {
  return [
    'flex min-h-7 pointer-coarse:min-h-11 items-center gap-1.5 rounded-md px-1.5 no-underline hover:bg-card',
    active ? 'bg-card text-fg' : prominent ? 'text-fg-muted hover:text-fg' : 'text-fg-subtle hover:text-fg',
  ]
}

/** A stopped session is quiet (the rest, no amber) when it does not wait for the person. */
export function isQuietSession(s: NeedsYouFields & { display_state: Session['display_state'] }): boolean {
  return !waitsForYou(s)
}
