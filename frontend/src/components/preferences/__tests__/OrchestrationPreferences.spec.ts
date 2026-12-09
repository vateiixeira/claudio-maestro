import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import OrchestrationPreferences from '../OrchestrationPreferences.vue'
import { jsonResponse, routeFetch } from '../../../test/factories'

enableAutoUnmount(afterEach)

const SETTINGS = { nested_worker_max_depth: 4, worker_auto_release: true, coordinator_approvals: false }
const SKILL_PATH = '/home/test/.claude/skills/maestro-orchestration/SKILL.md'

let puts: Array<Record<string, unknown>>
let posts: number
let settings: typeof SETTINGS
let skill: { installed: boolean; path: string; current: boolean }

beforeEach(() => {
  puts = []
  posts = 0
  settings = { ...SETTINGS }
  skill = { installed: false, path: SKILL_PATH, current: false }
})
afterEach(() => vi.unstubAllGlobals())

type Put = (body: Record<string, unknown>) => Response | undefined

function stub(opts: { put?: Put; install?: () => Response; settingsGet?: () => Response } = {}) {
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/orchestration/settings': () => opts.settingsGet?.() ?? jsonResponse(settings),
    'PUT /api/orchestration/settings': (init) => {
      const body = JSON.parse(String(init?.body)) as Record<string, unknown>
      puts.push(body)
      const custom = opts.put?.(body)
      if (custom) return custom
      settings = { ...settings, ...body } as typeof SETTINGS
      return jsonResponse(settings)
    },
    'GET /api/orchestration/skill': () => jsonResponse(skill),
    'POST /api/orchestration/skill': () => {
      posts++
      if (opts.install) return opts.install()
      skill = { ...skill, installed: true, current: true }
      return jsonResponse(skill)
    },
  }))
}

async function mountTab() {
  const w = mount(OrchestrationPreferences)
  await flushPromises()
  return w
}

const depth = (w: Awaited<ReturnType<typeof mountTab>>) => w.find<HTMLInputElement>('#orch-depth')
const autoRelease = (w: Awaited<ReturnType<typeof mountTab>>) => w.find('#orch-auto-release')
const approvals = (w: Awaited<ReturnType<typeof mountTab>>) => w.find('#orch-approvals')
const install = (w: Awaited<ReturnType<typeof mountTab>>) => w.find('[data-test="orch-skill-install"]')

async function typeDepth(w: Awaited<ReturnType<typeof mountTab>>, value: string) {
  // `setValue` fires `input` and then `change`, like typing and leaving the field.
  await depth(w).setValue(value)
  await flushPromises()
}

describe('aba Orquestração', () => {
  it('mostra os textos e os três valores gravados', async () => {
    settings = { nested_worker_max_depth: 7, worker_auto_release: false, coordinator_approvals: true }
    stub()
    const w = await mountTab()
    const text = w.text()
    expect(text).toContain('Orquestração de agentes')
    expect(text).toContain('Coordene vários agentes pelo Maestro: uma conversa divide o trabalho e outras conversas, os workers, fazem as partes.')
    expect(text).toContain('Profundidade de workers aninhados')
    expect(text).toContain('Quantas gerações de workers podem abrir os próprios workers. 1 deixa a árvore de agentes plana.')
    expect(text).toContain('Fechar workers que terminaram')
    expect(text).toContain('Fecha a conversa de um worker 2 minutos depois que ele termina, a menos que você escolha Manter aberta. Se ele voltar a trabalhar, os 2 minutos recomeçam quando terminar.')
    expect(text).toContain('Deixar o coordenador aprovar permissões dos workers')
    expect(text).toContain('Um agente coordenador pode permitir um pedido de permissão de um worker, com um motivo. Você continua vendo Permitir e Negar, e vale a primeira resposta.')
    expect(text).toContain('Como usar')
    expect(text).toContain('Numa conversa de projeto, peça ao Claude para orquestrar a tarefa.')
    expect(text).not.toContain('Claude Code')
    expect(depth(w).element.value).toBe('7')
    expect(autoRelease(w).attributes('aria-checked')).toBe('false')
    expect(approvals(w).attributes('aria-checked')).toBe('true')
  })

  it('a skill ainda não instalada oferece instalar e mostra a pasta', async () => {
    stub()
    const w = await mountTab()
    expect(install(w).text()).toBe('Instalar a skill')
    expect(w.text()).toContain('Ensina o Claude a usar maestro orchestration.')
    expect(w.text()).toContain(`Fica em ${SKILL_PATH}.`)
    expect(w.text()).not.toContain('Instalada.')
  })

  it('mudar um interruptor grava só aquela chave', async () => {
    stub()
    const w = await mountTab()
    await autoRelease(w).trigger('click')
    await flushPromises()
    expect(puts).toEqual([{ worker_auto_release: false }])
    expect(autoRelease(w).attributes('aria-checked')).toBe('false')
    await approvals(w).trigger('click')
    await flushPromises()
    expect(puts[1]).toEqual({ coordinator_approvals: true })
    expect(approvals(w).attributes('aria-checked')).toBe('true')
    expect(w.find('[role="alert"]').exists()).toBe(false)
  })

  it('o interruptor volta ao valor gravado e mostra o motivo quando o backend recusa', async () => {
    stub({ put: () => jsonResponse({ detail: 'A opção precisa ser verdadeiro ou falso.' }, 400) })
    const w = await mountTab()
    await autoRelease(w).trigger('click')
    await flushPromises()
    expect(autoRelease(w).attributes('aria-checked')).toBe('true')
    expect(w.find('[role="alert"]').text()).toBe('A opção precisa ser verdadeiro ou falso.')
  })

  it('a profundidade só grava ao confirmar, não a cada tecla', async () => {
    stub()
    const w = await mountTab()
    depth(w).element.value = '9'
    await depth(w).trigger('input')
    expect(puts).toEqual([])
    await depth(w).trigger('change')
    await flushPromises()
    expect(puts).toEqual([{ nested_worker_max_depth: 9 }])
    expect(depth(w).element.value).toBe('9')
  })

  it('confirmar a profundidade sem mudar nada não grava', async () => {
    stub()
    const w = await mountTab()
    await depth(w).trigger('change')
    await flushPromises()
    expect(puts).toEqual([])
  })

  it.each(['0', '100', '2.5', '', '-1'])('a profundidade "%s" não é enviada e mostra o intervalo', async (value) => {
    stub()
    const w = await mountTab()
    await typeDepth(w, value)
    expect(puts).toEqual([])
    expect(w.find('[role="alert"]').text()).toBe('A profundidade precisa ser um número inteiro de 1 a 99.')
    // Fixing the value clears the message and saves.
    await typeDepth(w, '3')
    expect(puts).toEqual([{ nested_worker_max_depth: 3 }])
    expect(w.find('[role="alert"]').exists()).toBe(false)
  })

  it('mostra a mensagem do backend quando ele recusa a profundidade e deixa o valor para corrigir', async () => {
    stub({ put: () => jsonResponse({ detail: 'A profundidade precisa ser um número inteiro de 1 a 99.' }, 400) })
    const w = await mountTab()
    await typeDepth(w, '12')
    expect(puts).toEqual([{ nested_worker_max_depth: 12 }])
    expect(w.find('[role="alert"]').text()).toBe('A profundidade precisa ser um número inteiro de 1 a 99.')
    expect(depth(w).element.value).toBe('12')
  })

  it('instalar a skill chama o POST e mostra Instalada.', async () => {
    stub()
    const w = await mountTab()
    await install(w).trigger('click')
    await flushPromises()
    expect(posts).toBe(1)
    expect(w.find('[data-test="orch-skill-status"]').text()).toBe('Instalada.')
    expect(install(w).text()).toBe('Reinstalar')
  })

  it('a skill já instalada mostra Instalada. e o botão Reinstalar', async () => {
    skill = { installed: true, path: SKILL_PATH, current: true }
    stub()
    const w = await mountTab()
    expect(w.find('[data-test="orch-skill-status"]').text()).toBe('Instalada.')
    expect(install(w).text()).toBe('Reinstalar')
  })

  it('a skill desatualizada oferece Reinstalar sem dizer Instalada.', async () => {
    skill = { installed: true, path: SKILL_PATH, current: false }
    stub()
    const w = await mountTab()
    expect(install(w).text()).toBe('Reinstalar')
    expect(w.find('[data-test="orch-skill-status"]').exists()).toBe(false)
  })

  it('a falha ao instalar mostra o motivo e não diz Instalada.', async () => {
    stub({ install: () => jsonResponse({ detail: 'Não foi possível gravar a skill.' }, 500) })
    const w = await mountTab()
    await install(w).trigger('click')
    await flushPromises()
    expect(w.find('[data-test="orch-skill-error"]').text()).toBe('Não foi possível gravar a skill.')
    expect(w.find('[data-test="orch-skill-status"]').exists()).toBe(false)
    expect(install(w).text()).toBe('Instalar a skill')
  })

  it('se não leu as configurações, avisa e deixa tentar de novo', async () => {
    let fail = true
    stub({ settingsGet: () => (fail ? jsonResponse({ detail: 'Servidor fora do ar.' }, 500) : jsonResponse(settings)) })
    const w = await mountTab()
    expect(w.find('[data-test="orch-load-error"]').text()).toContain('Servidor fora do ar.')
    expect(depth(w).attributes('disabled')).toBeDefined()
    fail = false
    await w.find('[data-test="orch-retry"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-test="orch-load-error"]').exists()).toBe(false)
    expect(depth(w).attributes('disabled')).toBeUndefined()
    expect(depth(w).element.value).toBe('4')
  })
})
