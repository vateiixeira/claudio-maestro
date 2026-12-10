import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useNoticeStore } from '../notice'

beforeEach(() => setActivePinia(createPinia()))

describe('store dos avisos', () => {
  it('guarda a mensagem e a limpa', () => {
    const notice = useNoticeStore()
    expect(notice.message).toBeNull()
    notice.show('Este bot foi apagado.')
    expect(notice.message).toBe('Este bot foi apagado.')
    notice.clear()
    expect(notice.message).toBeNull()
  })

  it('conta cada vez que um aviso é mostrado, mesmo repetido', () => {
    const notice = useNoticeStore()
    notice.show('Igual')
    notice.show('Igual')
    expect(notice.shownCount).toBe(2)
  })
})
