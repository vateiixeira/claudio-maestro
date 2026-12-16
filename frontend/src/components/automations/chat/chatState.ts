import { computed, inject, onBeforeUnmount, reactive, ref, watch, type Ref } from 'vue'
import { clockText } from '../../../automations/when'
import { SESSION_ID_KEY } from '../../../stores/changesPanel'
import { useAutomationsStore } from '../../../stores/automations'
import { useConversationStore } from '../../../stores/conversation'
import type { ConversationItem } from '../../../types/conversation'

// What the automation lines of a chat share: which review card is open, what this page already did to a line, the reading of the
// automations and the clock of a wait. State that has to outlive a line (a line is mounted again when the chat scrolls or reloads) lives
// here, at module level, and is forgotten when the page reloads.

const SIXTY_SECONDS = 60_000

/** The time of day of a moment, to the minute (`14:05`, `14h`): the seconds a run carries are not for a line to show. */
export const minuteText = (ms: number): string => clockText(ms - (ms % SIXTY_SECONDS))

/** The review card that is open in each chat (`sessionId` to the id of its item): opening one closes the others of the same chat. */
const openCards = reactive<Record<string, string>>({})

/** Opens and closes a review card; one open card per chat. Without a chat id the card is its own group. */
export function useCardDisclosure(itemId: string): { open: Ref<boolean>; set: (value: boolean) => void } {
  const sessionId = inject(SESSION_ID_KEY, null)
  const key = () => sessionId?.value ?? `alone:${itemId}`
  const open = computed(() => openCards[key()] === itemId)
  function set(value: boolean) {
    if (value) openCards[key()] = itemId
    else if (openCards[key()] === itemId) delete openCards[key()]
  }
  return { open, set }
}

/** The waits this page cancelled, with the time (ms): the automation is gone from the list a moment later, and a wait that is gone says nothing of how. */
export const cancelledWaits = reactive(new Map<string, number>())

/** The runs whose card "Não começou" this page sent again. */
export const sentAgainRuns = reactive(new Set<string>())

let reading: Promise<void> | null = null

/** Reads the automations when nobody did yet; lines mounted together share the one reading. */
export function ensureAutomations(): Promise<void> {
  const store = useAutomationsStore()
  if (store.loaded) return Promise.resolve()
  reading ??= store.load().finally(() => { reading = null })
  return reading
}

/** The id of the chat the line is in (null when it is shown alone) and its items, as the conversation has them now. */
export function useChatItems(): { sessionId: Ref<string | null>; items: Ref<ConversationItem[]> } {
  const injected = inject(SESSION_ID_KEY, null)
  const sessionId = computed(() => injected?.value ?? null)
  const conversations = useConversationStore()
  const items = computed(() => (sessionId.value ? conversations.get(sessionId.value)?.items ?? [] : []))
  return { sessionId, items }
}

/** `Date.now()` that moves by itself every minute while `active` is true (a deadline that may pass on this screen). */
export function useNow(active: () => boolean): Ref<number> {
  const now = ref(Date.now())
  let timer: ReturnType<typeof setInterval> | null = null
  const stop = () => {
    if (timer !== null) clearInterval(timer)
    timer = null
  }
  watch(
    active,
    (on) => {
      stop()
      if (!on) return
      now.value = Date.now()
      timer = setInterval(() => {
        now.value = Date.now()
        // The moment it was waiting for came: nothing is left to count.
        if (!active()) stop()
      }, SIXTY_SECONDS)
    },
    { immediate: true },
  )
  onBeforeUnmount(stop)
  return now
}

/** Forgets what the module holds; for the tests. */
export function resetChatState(): void {
  for (const key of Object.keys(openCards)) delete openCards[key]
  cancelledWaits.clear()
  sentAgainRuns.clear()
  reading = null
}
