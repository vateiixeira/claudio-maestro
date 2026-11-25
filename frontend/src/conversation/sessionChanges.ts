import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { errorMessage, getSessionChanges } from '../api/http'
import { useConversationStore } from '../stores/conversation'
import { useSessionsStore } from '../stores/sessions'
import type { ChangesGroup } from '../types/api'

/** Files changed in a session, including completed patches during a Codex turn. */
export function useSessionChanges(sessionId: () => string) {
  const conversations = useConversationStore()
  const sessions = useSessionsStore()
  const groups = ref<ChangesGroup[]>([])
  const loading = ref(false)
  const error = ref<string | null>(null)
  const total = computed(() => {
    let added = 0
    let removed = 0
    for (const group of groups.value) {
      for (const file of group.files) {
        added += file.added ?? 0
        removed += file.removed ?? 0
      }
    }
    return { added, removed }
  })

  // Only the newest answer is applied; older requests are aborted.
  let generation = 0
  let controller: AbortController | null = null
  let refreshTimer: ReturnType<typeof setTimeout> | undefined

  function cancelRefresh() {
    clearTimeout(refreshTimer)
    refreshTimer = undefined
  }

  async function reload(): Promise<void> {
    cancelRefresh()
    const mine = ++generation
    controller?.abort()
    const ctrl = (controller = new AbortController())
    loading.value = true
    try {
      const result = await getSessionChanges(sessionId(), ctrl.signal)
      if (mine !== generation) return
      groups.value = result.repos
      error.value = null
    } catch (e) {
      if (mine === generation) error.value = errorMessage(e)
    } finally {
      if (mine === generation) loading.value = false
    }
  }

  watch(sessionId, () => {
    groups.value = []
    void reload()
  })
  watch(() => conversations.get(sessionId())?.lastResult, (result, before) => {
    if (result && result !== before) void reload()
  })
  const codexEdits = computed(() => {
    if (sessions.find(sessionId())?.provider !== 'codex') return 0
    return conversations.get(sessionId())?.items.filter((item) =>
      item.type === 'tool' && item.name === 'Codex: alterações em arquivos'
      && !item.streaming && item.result?.is_error === false,
    ).length ?? 0
  })
  watch(codexEdits, (count, before) => {
    if (count <= before || refreshTimer !== undefined) return
    // Group bursts from a replay without waiting for the current turn to finish.
    refreshTimer = setTimeout(() => { void reload() }, 150)
  })
  onBeforeUnmount(() => {
    cancelRefresh()
    generation++
    controller?.abort()
  })
  void reload()

  return { groups, loading, error, total, reload }
}
