import { onBeforeUnmount, onMounted } from 'vue'
import { useRouter, type RouteLocationRaw } from 'vue-router'
import { isBareShortcut } from '../../../keyboardShortcutGuard'

/** Esc goes back to the page the visit came from; with no history behind it, to `fallback`. */
export function useEscapeBack(fallback: () => RouteLocationRaw): void {
  const router = useRouter()

  function onKey(event: KeyboardEvent): void {
    if (!isBareShortcut(event, 'Escape')) return
    event.preventDefault()
    if (router.options.history.state.back) router.back()
    else void router.push(fallback())
  }

  onMounted(() => window.addEventListener('keydown', onKey))
  onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
}
