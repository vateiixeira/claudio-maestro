import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { createAppRouter } from '../../../router'
import { jsonResponse, makeProject, makeSnapshot, routeFetch } from '../../../test/factories'
import { useProjectsStore } from '../../../stores/projects'
import { useGitStore } from '../../../stores/git'
import ConversationBlock from '../ConversationBlock.vue'
import type { ConversationItem } from '../../../types/conversation'

vi.mock('../../../api/socket', () => ({
  useEventSocket: () => ({
    onSession: () => () => {},
    onReconnect: () => () => {},
    onOpen: () => () => {},
  }),
}))

import ConversationThread from '../ConversationThread.vue'

enableAutoUnmount(afterEach)
let pinia: Pinia
beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  const projects = useProjectsStore(pinia)
  projects.projects = [makeProject({ id: 1 })]
  projects.loaded = true
  useGitStore(pinia).set(1, [])
})
afterEach(() => vi.unstubAllGlobals())

function bash(result: { content: string; is_error: boolean } | null): ConversationItem {
  return {
    type: 'tool', id: 't1', tool_use_id: 'tu1', name: 'Bash', input: { command: 'ls -la' },
    result: result ? { ...result, details: null } : null, streaming: false, parent_tool_use_id: null,
  } as ConversationItem
}

describe('camadas visuais do chat (opção A)', () => {
  it('Bash: cabeçalho solto e uma caixa só, com IN e OUT separados por uma linha', () => {
    const w = mount(ConversationBlock, { props: { item: bash({ content: 'saida', is_error: false }), sessionActive: false } })
    expect(w.find('[data-test="bash-header"]').classes()).not.toContain('bg-panel')
    const box = w.find('[data-test="bash-box"]')
    expect(box.classes()).toEqual(expect.arrayContaining(['bg-panel', 'border', 'border-line']))
    const cmd = box.find('[data-test="bash-command"]')
    expect(cmd.text()).toContain('Comando')
    expect(cmd.text()).toContain('ls -la')
    const out = box.find('[data-test="bash-output"]')
    expect(out.classes()).toEqual(expect.arrayContaining(['border-t', 'border-line']))
    expect(out.text()).toContain('Saída')
    expect(out.text()).toContain('saida')
  })

  it('Bash com erro mantém a saída em vermelho', () => {
    const w = mount(ConversationBlock, { props: { item: bash({ content: 'boom', is_error: true }), sessionActive: false } })
    expect(w.find('[data-test="tool-error"] [data-test="pane-toggle"]').classes()).toContain('text-diff-del-fg')
    expect(w.find('[data-test="bash-header"] [data-test="work-icon"]').classes()).toContain('text-diff-del-fg')
  })

  it('TextBlock tem corpo de 15px e largura de leitura própria', () => {
    const w = mount(ConversationBlock, { props: { item: { type: 'text', id: 'x', text: 'oi', streaming: false, parent_tool_use_id: null } } })
    expect(w.find('.markdown').classes()).toEqual(
      expect.arrayContaining(['answer', 'text-[0.9375rem]', 'leading-[1.65]']),
    )
    expect(w.find('.markdown').classes()).not.toContain('max-w-[90ch]')
  })

  it('a mensagem da pessoa fica à direita, em balão próprio', () => {
    const w = mount(ConversationBlock, { props: { item: { type: 'user', id: 'u', text: 'oi', images: [] } } })
    // Drawn from the right edge; the bubble comes first for the keyboard and the screen reader.
    const row = w.find('[data-test="user-message-row"]')
    expect(row.classes()).toContain('flex-row-reverse')
    const card = w.find('[data-test="user-message-card"]')
    expect(row.element.firstElementChild).toBe(card.element)
    expect(card.classes()).toEqual(expect.arrayContaining(['bg-own', 'rounded-2xl', 'rounded-br-sm']))
    expect(w.find('[data-test="user-message"]').classes()).toContain('text-fg')
    expect(w.text()).toContain('Você')
  })

  it('anexos da mensagem da pessoa são neutros', () => {
    const item = { type: 'user', id: 'u', text: 'oi', images: [{ type: 'image', media_type: 'image/png', size: 2048 }] }
    const w = mount(ConversationBlock, { props: { item: item as never } })
    const chip = w.find('[data-test="attachment"]')
    expect(chip.text()).toContain('Imagem')
    expect(chip.classes()).toEqual(expect.arrayContaining(['border-line-strong', 'text-fg-muted']))
    expect(chip.classes()).not.toContain('bg-panel')
  })

  it('resposta do modelo é texto corrido, sem balão, em qualquer nível', () => {
    const item: ConversationItem = { type: 'text', id: 'x', text: 'oi', streaming: false, parent_tool_use_id: null }
    const w = mount(ConversationBlock, { props: { item } })
    const body = w.find('.markdown')
    expect(body.classes()).not.toEqual(expect.arrayContaining(['bg-card']))
    expect(body.classes().some((c) => c.startsWith('rounded') || c.startsWith('border') || c.startsWith('px-'))).toBe(false)
    expect(w.find('[data-test="assistant-bubble"]').exists()).toBe(false)
  })

  it('rodapé do turno, trilho e superfície do chat', async () => {
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/sessions/s1': () => jsonResponse(makeSnapshot({
        seq: 1, state: 'running',
        items: [
          { type: 'user', id: 'u1', text: 'a' },
          { type: 'text', id: 'a', text: 'x', streaming: false, parent_tool_use_id: null },
          { type: 'text', id: 'a2', text: 'y', streaming: false, parent_tool_use_id: null },
          { type: 'user', id: 'u2', text: 'b' },
        ],
      })),
    }))
    const router = createAppRouter(createMemoryHistory())
    await router.push('/sessions/s1')
    const w = mount(ConversationThread, { props: { id: 's1', visible: true }, global: { plugins: [pinia, router] } })
    await flushPromises()
    const end = w.find('[data-test="turn-end"]')
    // Rodapé do turno: linha discreta, sem caixa; nos turnos antigos tudo em cinza.
    expect(end.classes()).not.toEqual(expect.arrayContaining(['bg-panel']))
    expect(end.find('[data-test="turn-end-label"]').classes()).toContain('text-fg-subtle')
    expect(end.find('.text-primary-soft').exists()).toBe(false)
    // A linha do trilho é discreta: line, não line-strong.
    expect(w.find('[data-test="rail-line"]').classes()).toContain('bg-line')
    expect(w.find('[data-test="turn"] .bg-line-strong').exists()).toBe(false)
    // As respostas do turno aparecem como texto corrido, sem balão.
    expect(w.findAll('[data-test="assistant-bubble"]')).toHaveLength(0)
    expect(w.find('.markdown').classes()).toContain('answer')
  })
})
