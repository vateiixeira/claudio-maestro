import { describe, expect, it } from 'vitest'
import { ref } from 'vue'
import { useFormDraft } from '../useFormDraft'

describe('useFormDraft', () => {
  it('nada mudou antes de saber o que está salvo', () => {
    const name = ref('')
    const { dirty } = useFormDraft({ name })
    name.value = 'x'
    expect(dirty.value).toBe(false)
  })

  it('acusa a mudança, some quando volta ao valor salvo e descarta', () => {
    const name = ref('a')
    const on = ref(false)
    const { dirty, settle, discard } = useFormDraft({ name, on })
    settle()
    name.value = 'b'
    expect(dirty.value).toBe(true)
    name.value = 'a'
    expect(dirty.value).toBe(false)
    on.value = true
    name.value = 'c'
    discard()
    expect([name.value, on.value, dirty.value]).toEqual(['a', false, false])
  })

  it('o número digitado e o texto salvo são a mesma resposta', () => {
    const days = ref<string | number>('3')
    const { dirty, settle } = useFormDraft({ days })
    settle()
    days.value = 3
    expect(dirty.value).toBe(false)
    days.value = 4
    expect(dirty.value).toBe(true)
  })
})
