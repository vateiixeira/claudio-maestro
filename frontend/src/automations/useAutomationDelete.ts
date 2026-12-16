import { getCurrentScope, onScopeDispose, ref } from 'vue'
import { putBotsSettings } from '../api/bots'
import { errorMessage } from '../api/http'
import { useBotsStore } from '../stores/bots'
import { useNoticeStore } from '../stores/notice'
import type { Automation } from '../types/automations'
import { DELETE_SKIP_NOTICE } from './texts'

/** What the dialog shows: the automation's name and whether it belongs to a bot or to a project (the body differs). */
export interface DeleteDialogState {
  name: string
  kind: 'bot' | 'project'
}

/**
 * The question before deleting an automation (RA U 2.8). `ask` resolves `true` when the person confirms (at once when she asked
 * not to be asked again) and `false` when she cancels; deleting is up to the caller. The screen draws
 * `<AutomationDeleteDialog v-if="dialog" v-bind="dialog" @confirm="confirm" @cancel="cancel" />`.
 * "Não perguntar de novo" saves `confirm_delete_automation: false`; if that cannot be saved the reason is shown and the
 * automation is deleted all the same, because that is what was confirmed.
 */
export function useAutomationDelete() {
  const bots = useBotsStore()
  const notice = useNoticeStore()
  const dialog = ref<DeleteDialogState | null>(null)
  let settle: ((deleteIt: boolean) => void) | null = null

  function close(deleteIt: boolean): void {
    dialog.value = null
    const done = settle
    settle = null
    done?.(deleteIt)
  }

  function ask(automation: Automation): Promise<boolean> {
    if (!bots.settings.confirm_delete_automation) return Promise.resolve(true)
    // A question still open is dismissed: only the newest one stays.
    close(false)
    dialog.value = { name: automation.name, kind: automation.bot ? 'bot' : 'project' }
    return new Promise((resolve) => { settle = resolve })
  }

  async function confirm(dontAsk = false): Promise<void> {
    // The dialog goes away at once (a second click finds nothing to confirm); the answer waits for the preference.
    const done = settle
    settle = null
    dialog.value = null
    if (dontAsk) {
      try {
        bots.settings = await putBotsSettings({ confirm_delete_automation: false })
        notice.show(DELETE_SKIP_NOTICE)
      } catch (failure) {
        notice.show(errorMessage(failure))
      }
    }
    done?.(true)
  }

  function cancel(): void {
    close(false)
  }

  // A screen that goes away with the question open leaves no promise waiting: it counts as a cancel.
  if (getCurrentScope()) onScopeDispose(() => close(false))

  return { ask, dialog, confirm, cancel }
}
