import { afterEach, expect, it } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import BotHeader from '../BotHeader.vue'
import { createAppRouter } from '../../../router'
import { useSessionsStore } from '../../../stores/sessions'
import { makeBot, makeBotChat, makeSession } from '../../../test/factories'

enableAutoUnmount(afterEach)

it('nas abas a fermata cheia é só da conversa que pede algo', () => {
  const pinia = createPinia()
  setActivePinia(pinia)
  const of = (session_id: string, extra: object) => makeSession({ session_id, display_state: 'waiting', ...extra })
  useSessionsStore(pinia).botSessions = {
    rest: of('rest', { state: 'idle', unread: false }),
    ask: of('ask', { state: 'awaiting_decision', pending_kind: 'question', unread: false }),
  }
  const chat = (sessionId: string) => makeBotChat({ id: `chat:${sessionId}`, sessionId, title: sessionId, home: false, state: 'waiting' })
  const w = mount(BotHeader, {
    props: { bot: makeBot(), chats: [chat('rest'), chat('ask')], activeChat: null, panelOpen: false },
    global: { plugins: [pinia, createAppRouter(createMemoryHistory())] },
  })
  expect(w.findAll('[data-test="chat-tab-state"]').map((icon) => icon.attributes('data-shape'))).toEqual(['fermata-quiet', 'fermata'])
})
