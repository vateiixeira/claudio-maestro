import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import AutomationEditorDialog from '../AutomationEditorDialog.vue'
import { createAppRouter } from '../../../../router'
import { loadDraftText, resetComposerDrafts } from '../../../../conversation/composerDrafts'
import { useBotsStore } from '../../../../stores/bots'
import { useProjectsStore } from '../../../../stores/projects'
import { useSessionsStore } from '../../../../stores/sessions'
import { jsonResponse, makeAutomation, makeBot, makeProject, makeSession, routeFetch } from '../../../../test/factories'
import type { Automation } from '../../../../types/automations'

enableAutoUnmount(afterEach)
afterEach(() => { vi.unstubAllGlobals(); resetComposerDrafts() })

const MODELS = [
  { value: 'default', displayName: 'Padrão', description: '' },
  { value: 'sonnet', displayName: 'Sonnet 5', description: '' },
  { value: 'haiku', displayName: 'Haiku 4.5', description: '' },
]

let sent: Array<{ method: string; url: string; body: Record<string, any> }>
let answer: (init?: RequestInit) => Response

async function mountEditor(props: { automation?: Automation | null; botId?: string | null } = {}) {
  sent = []
  answer = () => jsonResponse({ automation: makeAutomation({ id: 'novo' }) }, 201)
  useBotsStore().bots = [makeBot({ id: 'b1', name: 'Ana', chat_session_id: 'home1' }), makeBot({ id: 'b2', name: 'Beto', chat_session_id: 'home2' })]
  useProjectsStore().projects = [makeProject({ id: 7, name: 'loja-online', path: '/home/vi/dev/loja-online' }), makeProject({ id: 8, name: 'api', path: '/home/vi/dev/api' })]
  useSessionsStore().setForProject(7, [makeSession({ session_id: 's9', project_id: 7, worktree_name: 'feat-x', worktree_path: '/home/vi/dev/loja-online/.claude/worktrees/feat-x', git_branch: 'feat/x' })])
  const record = (init?: RequestInit) => {
    const url = 'x'
    sent.push({ method: init?.method ?? 'GET', url, body: JSON.parse(String(init?.body ?? 'null')) })
    return answer(init)
  }
  vi.stubGlobal('fetch', routeFetch({
    'GET /api/models': () => jsonResponse(MODELS),
    'POST /api/automations': record,
    'PATCH /api/automations/a1': record,
  }))
  const router = createAppRouter(createMemoryHistory())
  await router.push('/automacoes')
  const wrapper = mount(AutomationEditorDialog, { props, global: { plugins: [router] }, attachTo: document.body })
  await flushPromises()
  return { wrapper, router }
}

const find = (wrapper: VueWrapper, name: string) => wrapper.find(`[data-test="${name}"]`)
const get = (wrapper: VueWrapper, name: string) => wrapper.get(`[data-test="${name}"]`)

/** Picks an option by its label: a choice already on the screen, or an item of the menu the field opens (it lives in <body>). */
async function pick(wrapper: VueWrapper, field: string, label: string) {
  const choices = wrapper.findAll(`[data-test="${field}"] [role="radio"]`)
  if (choices.length > 0) {
    const choice = choices.find((entry) => entry.text().startsWith(label))
    if (!choice) throw new Error(`Sem opção "${label}" em ${field}`)
    await choice.trigger('click')
    return
  }
  await wrapper.get(`[data-test="${field}"] button[aria-haspopup]`).trigger('click')
  await flushPromises()
  const item = [...document.body.querySelectorAll<HTMLElement>('[role="menuitemradio"]')].find((entry) => entry.textContent?.trim().startsWith(label))
  if (!item) throw new Error(`Sem item "${label}" em ${field}`)
  item.click()
  await flushPromises()
}

const chosen = (wrapper: VueWrapper, field: string) => wrapper.get(`[data-test="${field}"] [aria-checked="true"]`).text()
const choices = (wrapper: VueWrapper, field: string) => wrapper.findAll(`[data-test="${field}"] [role="radio"]`).map((entry) => entry.text())
const fieldError = (wrapper: VueWrapper, field: string) => wrapper.get(`[data-test="${field}-field"] [role="alert"]`).text()

async function pickTarget(wrapper: VueWrapper, value: string) {
  await get(wrapper, 'editor-target').trigger('click')
  await wrapper.get(`[data-test="editor-target-option"][data-value="${value}"]`).trigger('click')
}

async function fillBasics(wrapper: VueWrapper, name = 'Resumo', prompt = 'Resuma os PRs.') {
  await get(wrapper, 'editor-name').setValue(name)
  await get(wrapper, 'editor-prompt').setValue(prompt)
}

const save = async (wrapper: VueWrapper) => {
  await get(wrapper, 'editor-save').trigger('click')
  await flushPromises()
}

beforeEach(() => setActivePinia(createPinia()))

describe('AutomationEditorDialog: criar', () => {
  it('traz os textos do plano', async () => {
    const { wrapper } = await mountEditor()
    expect(get(wrapper, 'editor-title').text()).toBe('Criar automação')
    expect(get(wrapper, 'editor-name').attributes('placeholder')).toBe('Revisão do repositório nos dias úteis')
    expect(get(wrapper, 'editor-name-field').get('label').text()).toBe('Nome da automação')
    expect(wrapper.text()).toContain('O que ela deve fazer?')
    expect(get(wrapper, 'editor-footer').text()).toBe('Depois de salva, roda sozinha até ser pausada.')
    expect(get(wrapper, 'editor-save').text()).toBe('Criar')
    expect(get(wrapper, 'editor-cancel').text()).toBe('Cancelar')
    expect(get(wrapper, 'editor-target').text()).toBe('Bot, Ana')
  })

  it('de bot manda o corpo certo', async () => {
    const { wrapper } = await mountEditor()
    await fillBasics(wrapper)
    await get(wrapper, 'editor-time').setValue('08:30')
    const before = Date.now()
    await save(wrapper)
    expect(sent).toHaveLength(1)
    expect(sent[0]!.method).toBe('POST')
    const body = sent[0]!.body
    expect(body).toMatchObject({
      name: 'Resumo', prompt: 'Resuma os PRs.', rrule: 'FREQ=DAILY;BYHOUR=8;BYMINUTE=30', enabled: true,
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      bot: { botId: 'b1', runsIn: 'new', resultsTo: 'chat', letBotReact: true },
    })
    expect(body.dtstart).toBeGreaterThanOrEqual(before)
    for (const key of ['workspace', 'reuseSession', 'model', 'effort', 'missedRunGraceMinutes', 'precheck']) expect(body).not.toHaveProperty(key)
    expect(wrapper.emitted('saved')![0]![1]).toBe(true)
  })

  it('o bot escolhido antes (?bot=) já vem selecionado', async () => {
    const { wrapper } = await mountEditor({ botId: 'b2' })
    expect(get(wrapper, 'editor-target').text()).toBe('Bot, Beto')
  })

  it('de bot com resultados, conversa e agente próprios', async () => {
    const { wrapper } = await mountEditor()
    await fillBasics(wrapper)
    await pick(wrapper, 'editor-cadence', 'A cada hora')
    await get(wrapper, 'editor-minute').setValue('15')
    await pick(wrapper, 'editor-model', 'Haiku 4.5')
    await pick(wrapper, 'editor-effort', 'alto')
    await save(wrapper)
    expect(sent[0]!.body).toMatchObject({
      rrule: 'FREQ=HOURLY;BYMINUTE=15',
      bot: { botId: 'b1', runsIn: 'new', resultsTo: 'chat', letBotReact: true, agentSetup: { model: 'haiku', effort: 'high' } },
    })
  })

  it('de bot: "Deixar reagir" nasce ligado, e desligado manda false', async () => {
    const { wrapper } = await mountEditor()
    expect(get(wrapper, 'editor-let-react').attributes('aria-checked')).toBe('true')
    await get(wrapper, 'editor-let-react').trigger('click')
    expect(get(wrapper, 'editor-let-react').attributes('aria-checked')).toBe('false')
    await fillBasics(wrapper)
    await save(wrapper)
    expect(sent[0]!.body.bot).toEqual({ botId: 'b1', runsIn: 'new', resultsTo: 'chat', letBotReact: false })
  })

  it('de bot: editar uma sem a chave abre desligado, e mexer em outra coisa não liga', async () => {
    const off = makeAutomation({ id: 'a1', bot: { botId: 'b1', runsIn: 'new', resultsTo: 'chat' } })
    const { wrapper } = await mountEditor({ automation: off })
    answer = () => jsonResponse({ automation: off })
    expect(get(wrapper, 'editor-let-react').attributes('aria-checked')).toBe('false')
    await get(wrapper, 'editor-name').setValue('Outro nome')
    await save(wrapper)
    expect(sent[0]!.body).toEqual({ name: 'Outro nome' })
  })

  it('de bot: desligar na edição manda false', async () => {
    const on = makeAutomation({ id: 'a1', bot: { botId: 'b1', runsIn: 'new', resultsTo: 'chat', letBotReact: true } })
    const { wrapper } = await mountEditor({ automation: on })
    answer = () => jsonResponse({ automation: on })
    expect(get(wrapper, 'editor-let-react').attributes('aria-checked')).toBe('true')
    await get(wrapper, 'editor-let-react').trigger('click')
    await save(wrapper)
    expect(sent[0]!.body).toEqual({ bot: { letBotReact: false } })
  })

  it('de bot: passar a rodar em conversa nova mostra o interruptor ligado e manda o que está na tela', async () => {
    const inChat = makeAutomation({ id: 'a1', bot: { botId: 'b1', runsIn: 'chat', resultsTo: 'chat' } })
    const { wrapper } = await mountEditor({ automation: inChat })
    answer = () => jsonResponse({ automation: inChat })
    await pick(wrapper, 'editor-runs-in', 'Uma conversa nova')
    expect(get(wrapper, 'editor-let-react').attributes('aria-checked')).toBe('true')
    await get(wrapper, 'editor-let-react').trigger('click')
    await save(wrapper)
    expect(sent[0]!.body).toEqual({ bot: { runsIn: 'new', letBotReact: false } })
  })

  it('no chat do bot o agente fica travado e "Deixar reagir" some com a conversa nova desligada', async () => {
    const { wrapper } = await mountEditor()
    expect(find(wrapper, 'editor-let-react').exists()).toBe(true)
    expect(find(wrapper, 'editor-model').exists()).toBe(true)
    await pick(wrapper, 'editor-runs-in', 'Chat de Ana')
    expect(find(wrapper, 'editor-let-react').exists()).toBe(false)
    expect(find(wrapper, 'editor-model').exists()).toBe(false)
    expect(get(wrapper, 'editor-agent-in-chat').text()).toBe('O agente deste chat')
    expect(get(wrapper, 'editor-agent-in-chat-help').text()).toBe('Quando roda numa conversa, a automação usa o agente dessa conversa.')
    await fillBasics(wrapper)
    await save(wrapper)
    expect(sent[0]!.body.bot).toEqual({ botId: 'b1', runsIn: 'chat', resultsTo: 'chat' })
  })

  it('sem resultados no Chat não há "Deixar reagir"', async () => {
    const { wrapper } = await mountEditor()
    await pick(wrapper, 'editor-results-to', 'Nenhum lugar')
    expect(find(wrapper, 'editor-let-react').exists()).toBe(false)
    await fillBasics(wrapper)
    await save(wrapper)
    expect(sent[0]!.body.bot).toEqual({ botId: 'b1', runsIn: 'new', resultsTo: 'none' })
  })

  it('bot não mostra pasta, conversa, horário perdido nem checagem; projeto mostra', async () => {
    const { wrapper } = await mountEditor()
    for (const field of ['editor-workspace', 'editor-session', 'editor-grace', 'editor-precheck']) expect(find(wrapper, field).exists()).toBe(false)
    expect(get(wrapper, 'editor-settings').text()).not.toContain('Se perder o horário')
    await pickTarget(wrapper, 'project:7')
    for (const field of ['editor-workspace', 'editor-session', 'editor-grace', 'editor-precheck']) expect(find(wrapper, field).exists()).toBe(true)
    for (const field of ['editor-runs-in', 'editor-results-to', 'editor-let-react']) expect(find(wrapper, field).exists()).toBe(false)
    expect(get(wrapper, 'editor-settings').text()).toContain('Se perder o horário')
  })

  it('as seções do bot e do projeto envolvem todos os campos delas', async () => {
    const { wrapper } = await mountEditor()
    const bot = get(wrapper, 'editor-bot-fields')
    for (const field of ['editor-runs-in', 'editor-results-to', 'editor-let-react', 'editor-model', 'editor-effort']) expect(bot.find(`[data-test="${field}"]`).exists(), field).toBe(true)
    await pickTarget(wrapper, 'project:7')
    const project = get(wrapper, 'editor-project-fields')
    for (const field of ['editor-workspace', 'editor-session', 'editor-model', 'editor-effort', 'editor-grace', 'editor-precheck']) expect(project.find(`[data-test="${field}"]`).exists(), field).toBe(true)
  })

  it('de projeto manda pasta, sessão, modelo, tolerância e precheck', async () => {
    const { wrapper } = await mountEditor()
    await fillBasics(wrapper, 'Auditoria', 'Rode a auditoria.')
    await pickTarget(wrapper, 'project:7')
    await pick(wrapper, 'editor-cadence', 'A cada hora')
    await pick(wrapper, 'editor-session', 'Continuar a última')
    await pick(wrapper, 'editor-grace', '3 horas')
    await pick(wrapper, 'editor-model', 'Sonnet 5')
    await get(wrapper, 'editor-precheck').setValue("gh pr list --json number -q '.[0].number'")
    await pick(wrapper, 'editor-precheck-timeout', '2 min')
    await save(wrapper)
    expect(sent[0]!.body).toMatchObject({
      name: 'Auditoria', prompt: 'Rode a auditoria.', rrule: 'FREQ=HOURLY;BYMINUTE=0', enabled: true,
      workspace: '/home/vi/dev/loja-online', reuseSession: true, model: 'sonnet', missedRunGraceMinutes: 180,
      precheck: { command: "gh pr list --json number -q '.[0].number'", timeoutSeconds: 120 },
    })
    expect(sent[0]!.body).not.toHaveProperty('bot')
    expect(sent[0]!.body).not.toHaveProperty('effort')
  })

  it('de projeto o padrão é 12 horas, sem precheck e sem modelo próprio', async () => {
    const { wrapper } = await mountEditor()
    await fillBasics(wrapper)
    await pickTarget(wrapper, 'project:8')
    expect(get(wrapper, 'editor-grace').text()).toContain('12 horas')
    expect(find(wrapper, 'editor-precheck-timeout').exists()).toBe(false)
    await save(wrapper)
    const body = sent[0]!.body
    expect(body).toMatchObject({ workspace: '/home/vi/dev/api', reuseSession: false, missedRunGraceMinutes: 720 })
    for (const key of ['model', 'effort', 'precheck']) expect(body).not.toHaveProperty(key)
  })

  it('a pasta oferece o projeto e as worktrees dele', async () => {
    const { wrapper } = await mountEditor()
    await pickTarget(wrapper, 'project:7')
    await pick(wrapper, 'editor-workspace', 'worktree feat-x')
    await fillBasics(wrapper)
    await save(wrapper)
    expect(sent[0]!.body.workspace).toBe('/home/vi/dev/loja-online/.claude/worktrees/feat-x')
  })

  it('as setas movem a opção ativa do alvo e Enter escolhe', async () => {
    const { wrapper } = await mountEditor()
    await get(wrapper, 'editor-target').trigger('click')
    const search = get(wrapper, 'editor-target-search')
    const active = () => document.getElementById(search.attributes('aria-activedescendant')!)?.textContent?.trim()
    expect(search.attributes('role')).toBe('combobox')
    expect(active()).toBe('Bot, Ana')
    await search.trigger('keydown', { key: 'ArrowDown' })
    expect(active()).toBe('Bot, Beto')
    await search.trigger('keydown', { key: 'ArrowDown' })
    await search.trigger('keydown', { key: 'ArrowUp' })
    expect(active()).toBe('Bot, Beto')
    await search.trigger('keydown', { key: 'Enter' })
    expect(wrapper.find('[data-test="editor-target-panel"]').exists()).toBe(false)
    expect(get(wrapper, 'editor-target').text()).toBe('Bot, Beto')
  })

  it('a busca do alvo filtra os bots e os projetos', async () => {
    const { wrapper } = await mountEditor()
    await get(wrapper, 'editor-target').trigger('click')
    expect(wrapper.findAll('[data-test="editor-target-option"]').map((o) => o.text())).toEqual(['Bot, Ana', 'Bot, Beto', 'loja-online', 'api'])
    await get(wrapper, 'editor-target-search').setValue('LOJA')
    expect(wrapper.findAll('[data-test="editor-target-option"]').map((o) => o.text())).toEqual(['loja-online'])
    await get(wrapper, 'editor-target-search').setValue('zzz')
    expect(get(wrapper, 'editor-target-empty').text()).toBe('Nenhum bot ou projeto bate com a busca.')
  })

  it('diz a agenda em palavras e a próxima execução antes de salvar', async () => {
    const { wrapper } = await mountEditor()
    await get(wrapper, 'editor-time').setValue('08:30')
    expect(get(wrapper, 'editor-next').text()).toMatch(/^Todo dia às 08:30\. A próxima execução será (hoje|amanhã) às 08:30\.$/)
    await pick(wrapper, 'editor-cadence', 'Expressão cron')
    expect(find(wrapper, 'editor-next').exists()).toBe(false)
    await get(wrapper, 'editor-cron').setValue('*/5 * * * *')
    expect(get(wrapper, 'editor-next').text()).toBe('O Maestro calcula a próxima execução ao salvar.')
  })

  it('Enter no nome salva', async () => {
    const { wrapper } = await mountEditor()
    await fillBasics(wrapper)
    await get(wrapper, 'editor-name').trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(sent).toHaveLength(1)
  })

  it('nome vazio e prompt vazio avisam e não mandam nada', async () => {
    const { wrapper } = await mountEditor()
    await save(wrapper)
    expect(fieldError(wrapper, 'editor-name')).toBe('Dê um nome à automação.')
    expect(fieldError(wrapper, 'editor-prompt')).toBe('Diga o que ela deve fazer.')
    expect(sent).toHaveLength(0)
  })

  it('cron vazio ou com campos errados não é enviado', async () => {
    const { wrapper } = await mountEditor()
    await fillBasics(wrapper)
    await pick(wrapper, 'editor-cadence', 'Expressão cron')
    expect(get(wrapper, 'editor-cron-status').text()).toBe('Escreva os cinco campos, separados por espaço.')
    await save(wrapper)
    expect(get(wrapper, 'editor-error').text()).toBe('Escreva os cinco campos, separados por espaço.')
    await get(wrapper, 'editor-cron').setValue('* * *')
    expect(get(wrapper, 'editor-cron-status').text()).toBe('Faltam campos: são cinco, separados por espaço.')
    await save(wrapper)
    expect(get(wrapper, 'editor-error').text()).toBe('Faltam campos: são cinco, separados por espaço.')
    expect(sent).toHaveLength(0)
    await get(wrapper, 'editor-cron').setValue('*/5 9-17 * * 1-5')
    expect(get(wrapper, 'editor-cron-status').text()).toBe('Os cinco campos estão preenchidos.')
    expect(get(wrapper, 'editor-cron-fields').text()).toBe('MinutoHoraDiaMêsDia da semana')
    await save(wrapper)
    expect(sent[0]!.body.rrule).toBe('*/5 9-17 * * 1-5')
  })

  it('o erro do backend fica no diálogo, com os campos, sem fechar', async () => {
    const { wrapper } = await mountEditor()
    answer = () => jsonResponse({ detail: { code: 'invalid', message: 'Cron com campo fora do intervalo.' } }, 400)
    await fillBasics(wrapper)
    await save(wrapper)
    expect(get(wrapper, 'editor-error').text()).toBe('Cron com campo fora do intervalo.')
    expect(wrapper.emitted('saved')).toBeUndefined()
    expect(wrapper.emitted('close')).toBeUndefined()
    expect((get(wrapper, 'editor-name').element as HTMLInputElement).value).toBe('Resumo')
    expect(get(wrapper, 'editor-save').attributes('disabled')).toBeUndefined()
  })

  it('durante o pedido o botão diz Salvando…', async () => {
    const { wrapper } = await mountEditor()
    let release!: () => void
    answer = () => { throw new Error('não deve') }
    vi.stubGlobal('fetch', routeFetch({
      'GET /api/models': () => jsonResponse(MODELS),
      'POST /api/automations': (() => new Promise<Response>((resolve) => { release = () => resolve(jsonResponse({ automation: makeAutomation() }, 201)) })) as unknown as () => Response,
    }))
    await fillBasics(wrapper)
    await get(wrapper, 'editor-save').trigger('click')
    await flushPromises()
    expect(get(wrapper, 'editor-save').text()).toBe('Salvando…')
    expect(get(wrapper, 'editor-save').attributes('disabled')).toBeDefined()
    release()
    await flushPromises()
    expect(wrapper.emitted('saved')).toHaveLength(1)
  })

  it('"Quando algo acontecer…" grava o rascunho no chat do bot e fecha', async () => {
    const { wrapper, router } = await mountEditor()
    await get(wrapper, 'editor-on-events').trigger('click')
    await flushPromises()
    expect(wrapper.emitted('close')).toHaveLength(1)
    expect(loadDraftText('home1')).toBe('Configure uma automação que rode quando ')
    expect(router.currentRoute.value.name).toBe('bot')
    expect(sent).toHaveLength(0)
  })

  it('para projeto não há "Quando algo acontecer…" nem "Só em eventos"', async () => {
    const { wrapper } = await mountEditor()
    await pickTarget(wrapper, 'project:7')
    expect(choices(wrapper, 'editor-cadence')).toEqual(['A cada hora', 'Todo dia', 'Dias úteis', 'Um dia da semana', 'Expressão cron'])
    expect(find(wrapper, 'editor-on-events').exists()).toBe(false)
  })

  it('semanal pede o dia, e o domingo é o zero', async () => {
    const { wrapper } = await mountEditor()
    await fillBasics(wrapper)
    await pick(wrapper, 'editor-cadence', 'Um dia da semana')
    await pick(wrapper, 'editor-day', 'Domingo')
    await save(wrapper)
    expect(sent[0]!.body.rrule).toBe('FREQ=WEEKLY;BYDAY=SU;BYHOUR=9;BYMINUTE=0')
  })
})

describe('AutomationEditorDialog: editar', () => {
  const saved = makeAutomation({ id: 'a1', name: 'Resumo diário', prompt: 'Resuma.', rrule: 'FREQ=DAILY;BYHOUR=8;BYMINUTE=30' })

  beforeEach(() => { vi.useRealTimers() })

  it('traz o que está salvo e não deixa trocar o bot', async () => {
    const { wrapper } = await mountEditor({ automation: saved })
    expect(get(wrapper, 'editor-title').text()).toBe('Editar automação')
    expect((get(wrapper, 'editor-name').element as HTMLInputElement).value).toBe('Resumo diário')
    expect((get(wrapper, 'editor-time').element as HTMLInputElement).value).toBe('08:30')
    expect(get(wrapper, 'editor-target').attributes('disabled')).toBeDefined()
    expect(get(wrapper, 'editor-save').text()).toBe('Salvar alterações')
  })

  it('uma pausada diz que não roda até ser retomada', async () => {
    const { wrapper } = await mountEditor({ automation: { ...saved, enabled: false } })
    expect(get(wrapper, 'editor-next').text()).toBe('Todo dia às 08:30. Está pausada: não roda até ser retomada.')
  })

  it('manda só o que mudou', async () => {
    const { wrapper } = await mountEditor({ automation: saved })
    answer = () => jsonResponse({ automation: saved })
    await get(wrapper, 'editor-name').setValue('Outro nome')
    await save(wrapper)
    expect(sent[0]!.method).toBe('PATCH')
    expect(sent[0]!.body).toEqual({ name: 'Outro nome' })
    expect(wrapper.emitted('saved')![0]![1]).toBe(false)
  })

  it('a agenda muda junto com o dtstart', async () => {
    const { wrapper } = await mountEditor({ automation: saved })
    answer = () => jsonResponse({ automation: saved })
    await pick(wrapper, 'editor-cadence', 'Dias úteis')
    await save(wrapper)
    const body = sent[0]!.body
    expect(Object.keys(body).sort()).toEqual(['dtstart', 'rrule'])
    expect(body.rrule).toBe('FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=8;BYMINUTE=30')
    expect(typeof body.dtstart).toBe('number')
  })

  describe('uma agenda salva que o editor não representa', () => {
    const odd = 'FREQ=WEEKLY;BYDAY=MO,WE,FR;BYHOUR=9;BYMINUTE=0'

    it('aparece como "Agenda personalizada", com a regra como está e sem aviso', async () => {
      const { wrapper } = await mountEditor({ automation: makeAutomation({ id: 'a1', rrule: odd }) })
      expect(chosen(wrapper, 'editor-cadence')).toBe('Agenda personalizada')
      expect(get(wrapper, 'editor-custom-rule').text()).toBe(odd)
      expect(find(wrapper, 'editor-cron').exists()).toBe(false)
      expect(find(wrapper, 'editor-cron-status').exists()).toBe(false)
    })

    it('editar só o nome manda só o nome', async () => {
      const { wrapper } = await mountEditor({ automation: makeAutomation({ id: 'a1', rrule: odd }) })
      answer = () => jsonResponse({ automation: saved })
      await get(wrapper, 'editor-name').setValue('Outro')
      await save(wrapper)
      expect(wrapper.find('[data-test="editor-error"]').exists()).toBe(false)
      expect(sent[0]!.body).toEqual({ name: 'Outro' })
    })

    it('dá para trocar por um preset', async () => {
      const { wrapper } = await mountEditor({ automation: makeAutomation({ id: 'a1', rrule: odd }) })
      answer = () => jsonResponse({ automation: saved })
      await pick(wrapper, 'editor-cadence', 'Todo dia')
      await save(wrapper)
      expect(sent[0]!.body.rrule).toBe('FREQ=DAILY;BYHOUR=9;BYMINUTE=0')
    })

    it('trocar por cron começa com o campo vazio, não com a RRULE', async () => {
      const { wrapper } = await mountEditor({ automation: makeAutomation({ id: 'a1', rrule: odd }) })
      await pick(wrapper, 'editor-cadence', 'Expressão cron')
      expect((get(wrapper, 'editor-cron').element as HTMLInputElement).value).toBe('')
    })

    it('um cron salvo que o editor acha estranho, sem mudar, fica por conta do backend', async () => {
      const { wrapper } = await mountEditor({ automation: makeAutomation({ id: 'a1', rrule: '* * *' }) })
      answer = () => jsonResponse({ automation: saved })
      await get(wrapper, 'editor-name').setValue('Outro')
      await save(wrapper)
      expect(sent[0]!.body).toEqual({ name: 'Outro' })
    })

    it('mas um cron que mudou é conferido', async () => {
      const { wrapper } = await mountEditor({ automation: makeAutomation({ id: 'a1', rrule: '*/5 * * * *' }) })
      await get(wrapper, 'editor-cron').setValue('* * *')
      await save(wrapper)
      expect(get(wrapper, 'editor-error').text()).toBe('Faltam campos: são cinco, separados por espaço.')
      expect(sent).toHaveLength(0)
    })
  })

  it('um cron equivalente ao preset conta como a mesma agenda', async () => {
    const { wrapper } = await mountEditor({ automation: makeAutomation({ id: 'a1', rrule: '30 8 * * *' }) })
    expect(chosen(wrapper, 'editor-cadence')).toBe('Todo dia')
    await save(wrapper)
    expect(sent).toHaveLength(0)
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('de bot: mudar onde roda e o agente manda só a parte do bot', async () => {
    const withSetup = makeAutomation({ id: 'a1', bot: { botId: 'b1', runsIn: 'new', resultsTo: 'chat', agentSetup: { model: 'sonnet', effort: 'high' } } })
    const { wrapper } = await mountEditor({ automation: withSetup })
    answer = () => jsonResponse({ automation: withSetup })
    expect(get(wrapper, 'editor-model').text()).toContain('Sonnet 5')
    await pick(wrapper, 'editor-runs-in', 'Chat de Ana')
    await save(wrapper)
    expect(sent[0]!.body).toEqual({ bot: { runsIn: 'chat', agentSetup: null } })
  })

  it('de bot: voltar o agente a "Igual a" limpa o agentSetup', async () => {
    const withSetup = makeAutomation({ id: 'a1', bot: { botId: 'b1', runsIn: 'new', resultsTo: 'chat', agentSetup: { model: 'sonnet' } } })
    const { wrapper } = await mountEditor({ automation: withSetup })
    answer = () => jsonResponse({ automation: withSetup })
    await pick(wrapper, 'editor-model', 'Igual a Ana')
    await save(wrapper)
    expect(sent[0]!.body).toEqual({ bot: { agentSetup: null, letBotReact: false } })
  })

  it('de bot com chat salvo pela CLI: aparece pelo título e fica selecionado', async () => {
    const inChat = makeAutomation({ id: 'a1', bot: { botId: 'b1', runsIn: 'chat', resultsTo: 'chat', chat: { sessionId: 'c9', title: 'Revisões' } } })
    const { wrapper } = await mountEditor({ automation: inChat })
    expect(chosen(wrapper, 'editor-runs-in')).toBe('Revisões')
    expect(find(wrapper, 'editor-model').exists()).toBe(false)
    await pick(wrapper, 'editor-runs-in', 'Uma conversa nova')
    await pick(wrapper, 'editor-runs-in', 'Revisões')
    await get(wrapper, 'editor-name').setValue('Novo')
    await save(wrapper)
    expect(sent[0]!.body).toEqual({ name: 'Novo' })
  })

  it('de projeto: manda a pasta, o precheck e a tolerância que mudaram', async () => {
    const project = makeAutomation({
      id: 'a1', bot: null, projectId: 7, workspacePath: null, reuseSession: false, model: 'sonnet', effort: null,
      missedRunGraceMinutes: 720, precheck: { command: 'true', timeoutSeconds: 60 },
    })
    const { wrapper } = await mountEditor({ automation: project })
    answer = () => jsonResponse({ automation: project })
    expect(get(wrapper, 'editor-target').text()).toBe('loja-online')
    expect((get(wrapper, 'editor-precheck').element as HTMLInputElement).value).toBe('true')
    await pick(wrapper, 'editor-workspace', 'worktree feat-x')
    await pick(wrapper, 'editor-grace', '24 horas')
    await get(wrapper, 'editor-precheck').setValue('')
    await save(wrapper)
    expect(sent[0]!.body).toEqual({
      workspace: '/home/vi/dev/loja-online/.claude/worktrees/feat-x', missedRunGraceMinutes: 1440, precheck: null,
    })
  })

  it('de projeto só troca de projeto, nunca vira bot', async () => {
    const project = makeAutomation({ id: 'a1', bot: null, projectId: 7 })
    const { wrapper } = await mountEditor({ automation: project })
    await get(wrapper, 'editor-target').trigger('click')
    expect(wrapper.findAll('[data-test="editor-target-option"]').map((o) => o.text())).toEqual(['loja-online', 'api'])
  })

  it('mostra os eventos e leva a edição para o chat do bot', async () => {
    const withEvents = makeAutomation({ id: 'a1', name: 'Vigia', rrule: '', on: [{ id: 'r1', source: 'github', event: 'pr_opened' }] })
    const { wrapper, router } = await mountEditor({ automation: withEvents })
    expect(get(wrapper, 'editor-event').text()).toBe('github.pr_opened')
    expect(chosen(wrapper, 'editor-cadence')).toBe('Só em eventos')
    expect(get(wrapper, 'editor-events-edit').text()).toBe('Editar no chat')
    await get(wrapper, 'editor-events-edit').trigger('click')
    await flushPromises()
    expect(wrapper.emitted('close')).toHaveLength(1)
    expect(loadDraftText('home1')).toBe('Mude a automação “Vigia”: ')
    expect(router.currentRoute.value.name).toBe('bot')
  })

  it('com eventos, "Quando algo acontecer…" usa o rascunho de acrescentar', async () => {
    const withEvents = makeAutomation({ id: 'a1', name: 'Vigia', on: [{ id: 'r1', source: 'github', event: 'pr_opened' }] })
    const { wrapper } = await mountEditor({ automation: withEvents })
    await get(wrapper, 'editor-on-events').trigger('click')
    expect(loadDraftText('home1')).toBe('Mude a automação “Vigia” para que também rode quando ')
  })

  it('sem eventos não há a seção nem "Só em eventos"', async () => {
    const { wrapper } = await mountEditor({ automation: saved })
    expect(find(wrapper, 'editor-events').exists()).toBe(false)
    expect(choices(wrapper, 'editor-cadence')).not.toContain('Só em eventos')
    expect(get(wrapper, 'editor-on-events').text()).toBe('Quando algo acontecer…')
  })
})
