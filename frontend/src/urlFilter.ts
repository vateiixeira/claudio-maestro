import { computed, nextTick, ref, watch, type WritableComputedRef } from 'vue'
import { useRoute, useRouter, type Router } from 'vue-router'

// What changed since the last write, by query key. Filters set in the same moment leave together, in one navigation:
// two `replace` calls in a row would each start from the old address and the last one would drop the first.
const pending = new WeakMap<Router, Map<string, string | undefined>>()

function write(router: Router, key: string, value: string | undefined): void {
  const waiting = pending.get(router)
  if (waiting) {
    waiting.set(key, value)
    return
  }
  const changes = new Map([[key, value]])
  pending.set(router, changes)
  void nextTick(() => {
    pending.delete(router)
    const query = { ...router.currentRoute.value.query }
    for (const [name, next] of changes) {
      if (next === undefined) delete query[name]
      else query[name] = next
    }
    void router.replace({ query })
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
