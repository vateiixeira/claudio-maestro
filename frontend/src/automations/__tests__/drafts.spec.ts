import { beforeEach, describe, expect, it, vi } from 'vitest'
import { loadDraftText, resetComposerDrafts } from '../../conversation/composerDrafts'
import { botRoute } from '../../bots/routes'
import { makeBot } from '../../test/factories'
import { openBotChatWithDraft } from '../drafts'
import { automationRunRoute, automationRunsRoute, automationsRoute } from '../routes'

const router = { push: vi.fn(async () => undefined) }

beforeEach(() => {
  resetComposerDrafts()
  router.push.mockClear()
})

describe('openBotChatWithDraft', () => {
  it('sem chat, deixa o rascunho no Home Chat e abre a página do bot', async () => {
    await openBotChatWithDraft(router, makeBot({ id: 'b1', chat_session_id: 'home1' }), 'Monte uma automação que ')
    expect(loadDraftText('home1')).toBe('Monte uma automação que ')
    expect(router.push).toHaveBeenCalledWith(botRoute('b1'))
  })

  it('com chat, deixa o rascunho nele e abre a página do bot nesse chat', async () => {
    await openBotChatWithDraft(router, makeBot({ id: 'b1', chat_session_id: 'home1' }), 'Ajuste a automação', 'side1')
    expect(loadDraftText('side1')).toBe('Ajuste a automação')
    expect(loadDraftText('home1')).toBe('')
    expect(router.push).toHaveBeenCalledWith(botRoute('b1', 'side1'))
  })

  it('um bot sem Home Chat só abre a página', async () => {
    await openBotChatWithDraft(router, makeBot({ id: 'b1', chat_session_id: null }), 'Monte uma automação que ')
    expect(loadDraftText('home1')).toBe('')
    expect(router.push).toHaveBeenCalledWith(botRoute('b1'))
  })
})

describe('rotas das automações', () => {
  it('automationsRoute leva só os filtros que existem', () => {
    expect(automationsRoute()).toEqual({ name: 'automations', query: {} })
    expect(automationsRoute({ bot: 'b1' })).toEqual({ name: 'automations', query: { bot: 'b1' } })
    expect(automationsRoute({ bot: 'b1', automation: 'a1' })).toEqual({ name: 'automations', query: { bot: 'b1', automation: 'a1' } })
    expect(automationsRoute({ bot: null, automation: 'a1' })).toEqual({ name: 'automations', query: { automation: 'a1' } })
  })

  it('o histórico e o run têm as suas rotas', () => {
    expect(automationRunsRoute('a1')).toEqual({ name: 'automation-runs', params: { id: 'a1' } })
    expect(automationRunRoute('r1')).toEqual({ name: 'automation-run', params: { runId: 'r1' } })
  })
})
