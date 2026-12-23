import { ref } from 'vue'
import { fill } from '../bots/texts'
import { useAutomationsStore } from '../stores/automations'
import { useNoticeStore } from '../stores/notice'
import type { Automation } from '../types/automations'
import { PAUSED_NOTICE, RESUMED_NOTICE, UNDO } from './texts'

/** Pauses or resumes an automation without asking: the notice offers "Desfazer". `busy` has the ones on their way. */
export function useAutomationToggle() {
  const store = useAutomationsStore()
  const notice = useNoticeStore()
  const busy = ref(new Set<string>())

  async function toggle(automation: Automation): Promise<void> {
    const { id, name } = automation
    if (busy.value.has(id)) return
    const enabled = !automation.enabled
    busy.value.add(id)
    try {
      if (await store.setEnabled(id, enabled)) {
        notice.show(fill(enabled ? RESUMED_NOTICE : PAUSED_NOTICE, { name }), { label: UNDO, run: () => store.setEnabled(id, !enabled) })
      }
    } finally {
      busy.value.delete(id)
    }
  }

  return { busy, toggle }
}
