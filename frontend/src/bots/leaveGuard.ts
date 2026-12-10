// Leaving the settings of a bot (closing the panel, another tab, another route) can lose an edit that is waiting for a choice:
// the soul that changed on the disk. What holds such an edit registers a guard while it exists; whoever is about to leave
// asks `confirmLeave()` first and stays when it answers `false`. As in the Orca (`useBotSettingsLeaveGuard`).

/** Answers whether the person may leave; a guard that holds nothing answers `true` at once. */
export type LeaveGuard = () => Promise<boolean>

const guards = new Set<LeaveGuard>()

/** Registers a guard and returns the function that removes it. */
export function registerLeaveGuard(guard: LeaveGuard): () => void {
  guards.add(guard)
  return () => { guards.delete(guard) }
}

/** `true` when no guard asks to stay; the guards are asked one after the other and the first `false` stops the leaving. */
export async function confirmLeave(): Promise<boolean> {
  for (const guard of [...guards]) {
    if (!(await guard())) return false
  }
  return true
}
