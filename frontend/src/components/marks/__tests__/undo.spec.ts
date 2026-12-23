import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { finishWithUndo, markWithUndo } from '../undo'
import { useNoticeStore } from '../../../stores/notice'
import { useSessionsStore } from '../../../stores/sessions'
import { makeSession } from '../../../test/factories'

beforeEach(() => setActivePinia(createPinia()))
afterEach(() => vi.restoreAllMocks())

const later = () => Math.floor(Date.now() / 1000) + 3600

describe('desfazer uma marcação', () => {
  it('descartar avisa, e Desfazer tira a marca', async () => {
    const spy = vi.spyOn(useSessionsStore(), 'setMark').mockResolvedValue()
    await markWithUndo(makeSession({ session_id: 's1' }), 'discarded')
    const notice = useNoticeStore()
    expect(notice.message).toBe('Conversa descartada.')
    expect(notice.action?.label).toBe('Desfazer')
    notice.runAction()
    expect(spy).toHaveBeenLastCalledWith('s1', null)
  })

  it('Desfazer devolve a marca de antes, com a nota e a data', async () => {
    const spy = vi.spyOn(useSessionsStore(), 'setMark').mockResolvedValue()
    const until = later()
    await markWithUndo(makeSession({ session_id: 's1', mark: 'on_hold', mark_until: until }), 'discarded')
    useNoticeStore().runAction()
    expect(spy).toHaveBeenLastCalledWith('s1', 'on_hold', { mark_until: until })

    await markWithUndo(makeSession({ session_id: 's1', mark: 'blocked', mark_note: 'deploy' }), null)
    expect(useNoticeStore().message).toBe('Marcação removida.')
    useNoticeStore().runAction()
    expect(spy).toHaveBeenLastCalledWith('s1', 'blocked', { mark_note: 'deploy' })
  })

  it('uma data que já passou não volta, porque o servidor a recusa', async () => {
    const spy = vi.spyOn(useSessionsStore(), 'setMark').mockResolvedValue()
    await markWithUndo(makeSession({ session_id: 's1', mark: 'on_hold', mark_until: 1000 }), 'review')
    useNoticeStore().runAction()
    expect(spy).toHaveBeenLastCalledWith('s1', 'on_hold', {})
  })

  it('se a marcação falha, não avisa nada e o erro sobe', async () => {
    vi.spyOn(useSessionsStore(), 'setMark').mockRejectedValue(new Error('falhou'))
    await expect(markWithUndo(makeSession(), 'review')).rejects.toThrow('falhou')
    expect(useNoticeStore().message).toBeNull()
  })
})

describe('desfazer o fim de uma conversa', () => {
  it('finalizar avisa, e Desfazer reabre', async () => {
    const spy = vi.spyOn(useSessionsStore(), 'setFinished').mockResolvedValue()
    await finishWithUndo(makeSession({ session_id: 's1' }), true)
    expect(useNoticeStore().message).toBe('Conversa finalizada.')
    useNoticeStore().runAction()
    expect(spy.mock.calls).toEqual([['s1', true], ['s1', false]])
  })

  it('a falha do desfazer aparece no aviso', async () => {
    vi.spyOn(useSessionsStore(), 'setFinished').mockResolvedValueOnce().mockRejectedValueOnce(new Error('sem resposta'))
    await finishWithUndo(makeSession({ session_id: 's1' }), false)
    expect(useNoticeStore().message).toBe('Conversa reaberta.')
    useNoticeStore().runAction()
    await flushPromises()
    expect(useNoticeStore().message).toBe('Não deu para desfazer. sem resposta')
  })
})
