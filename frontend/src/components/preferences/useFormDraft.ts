import { computed, ref, type Ref } from 'vue'

// Numbers typed in a field may come back as a number: "3" and 3 are the same answer.
const same = (_key: string, value: unknown) => (typeof value === 'number' ? String(value) : value)

/**
 * What a form with a save button has over the saved values. `settle()` says that what is on the screen is what is saved,
 * `dirty` is whether something changed since then and `discard()` puts the saved values back.
 */
export function useFormDraft(fields: Record<string, Ref<any>>) {
  const read = () => Object.fromEntries(Object.entries(fields).map(([key, field]) => [key, field.value]))
  const saved = ref<Record<string, unknown> | null>(null)
  const dirty = computed(() => saved.value !== null && JSON.stringify(read(), same) !== JSON.stringify(saved.value, same))
  function settle() {
    saved.value = read()
  }
  function discard() {
    if (!saved.value) return
    for (const [key, field] of Object.entries(fields)) field.value = saved.value[key]
  }
  return { dirty, settle, discard }
}
