import { computed, nextTick, ref, watch, type WritableComputedRef } from 'vue'
import { useRoute, useRouter, type Router } from 'vue-router'

// What the filters asked for and the address does not show yet. Filters set in the same moment leave together, in one
// navigation; and one set while the last navigation is still on its way takes along what that one carried, because it
// starts from the old address and cancels it.
interface Waiting {
  changes: Map<string, string | undefined>
  scheduled: boolean
  run: number
}
const pending = new WeakMap<Router, Waiting>()

function write(router: Router, key: string, value: string | undefined): void {
  const waiting = pending.get(router) ?? { changes: new Map(), scheduled: false, run: 0 }
  pending.set(router, waiting)
  waiting.changes.set(key, value)
  if (waiting.scheduled) return
  waiting.scheduled = true
  void nextTick(async () => {
    waiting.scheduled = false
    const run = ++waiting.run
    const query = { ...router.currentRoute.value.query }
    for (const [name, next] of waiting.changes) {
      if (next === undefined) delete query[name]
      else query[name] = next
    }
    // A navigation to another page that starts right after this one cancels it, and that is fine.
    await router.replace({ query }).catch(() => {})
    if (waiting.run === run && !waiting.scheduled) waiting.changes.clear()
  })
}

/**
 * A filter that lives in the address (`?busca=`, `?projeto=`), so a reload, the back button and a copied link keep it.
 * It answers at once and the address follows. `allowed` refuses what the address may bring and the screen does not know.
 */
export function useUrlFilter(key: string, fallback = '', allowed?: (value: string) => boolean): WritableComputedRef<string> {
  const route = useRoute()
  const router = useRouter()
  const read = () => {
    const raw = route.query[key]
    const value = typeof raw === 'string' ? raw : ''
    return value && (!allowed || allowed(value)) ? value : fallback
  }
  const current = ref(read())
  watch(() => route.query[key], () => { current.value = read() })
  return computed({
    get: () => current.value,
    set: (value) => {
      if (value === current.value) return
      current.value = value
      write(router, key, value && value !== fallback ? value : undefined)
    },
  })
}
