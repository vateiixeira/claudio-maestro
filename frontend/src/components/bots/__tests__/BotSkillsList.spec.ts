import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import BotSkillsList from '../BotSkillsList.vue'
import { jsonResponse, routeFetch } from '../../../test/factories'

enableAutoUnmount(afterEach)

let skills: unknown[] = []
let opened: string[] = []

beforeEach(() => {
  skills = []
  opened = []
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/bots/b1/skills': () => jsonResponse(skills),
    'POST /api/open-in-editor': (init) => { opened.push(JSON.parse(String(init?.body)).path); return jsonResponse({}) },
  }))
})

async function mountList() {
  const wrapper = mount(BotSkillsList, { props: { botId: 'b1' } })
  await flushPromises()
  return wrapper
}

describe('BotSkillsList', () => {
  it('lists the skills with name and description, read only', async () => {
    skills = [
      { name: 'pedidos', description: 'Fecha pedidos da loja.', path: '/data/bots/ana/skills/pedidos' },
      { name: 'relatorio', description: 'Monta o relatório do dia.', path: '/data/bots/ana/skills/relatorio' },
    ]
    const wrapper = await mountList()
    const rows = wrapper.findAll('[data-test="skill-row"]')
    expect(rows).toHaveLength(2)
    expect(rows[0].get('[data-test="skill-name"]').text()).toBe('pedidos')
    expect(rows[0].get('[data-test="skill-description"]').text()).toBe('Fecha pedidos da loja.')
    expect(wrapper.get('[data-test="skills-read-only"]').text()).toBe('Só leitura. Para mudar, edite os arquivos na pasta do bot.')
    expect(wrapper.find('[data-test="skills-empty"]').exists()).toBe(false)
  })

  it('opens the folder of a skill in the editor', async () => {
    skills = [{ name: 'pedidos', description: 'Fecha pedidos.', path: '/data/bots/ana/skills/pedidos' }]
    const wrapper = await mountList()
    const open = wrapper.get('[data-test="skill-open"]')
    expect(open.text()).toBe('Abrir pasta')
    await open.trigger('click')
    await flushPromises()
    expect(opened).toEqual(['/data/bots/ana/skills/pedidos'])
  })

  it('says there are no own skills when the list is empty', async () => {
    const wrapper = await mountList()
    expect(wrapper.get('[data-test="skills-empty"]').text()).toBe('Ainda sem skills próprias.')
    expect(wrapper.findAll('[data-test="skill-row"]')).toHaveLength(0)
  })

  it('shows the message when the skills cannot be read', async () => {
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots/b1/skills': () => jsonResponse({ detail: { code: 'bot_not_found', message: 'Bot não encontrado.' } }, 404),
    }))
    const wrapper = await mountList()
    expect(wrapper.get('[data-test="skills-error"]').text()).toBe('Bot não encontrado.')
  })

  it('shows the error of opening in the editor', async () => {
    skills = [{ name: 'pedidos', description: '', path: '/x' }]
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/bots/b1/skills': () => jsonResponse(skills),
      'POST /api/open-in-editor': () => jsonResponse({ detail: 'Editor não encontrado.' }, 400),
    }))
    const wrapper = await mountList()
    await wrapper.get('[data-test="skill-open"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-test="skills-error"]').text()).toBe('Editor não encontrado.')
  })
})
