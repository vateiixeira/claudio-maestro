import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import BotItemSnoozeDialog from '../BotItemSnoozeDialog.vue'
import { formatSnoozeTime, SNOOZE_MAX_MS } from '../../../../bots/itemSnooze'

enableAutoUnmount(afterEach)

const local = (y: number, m: number, d: number, h = 0, min = 0) => new Date(y, m - 1, d, h, min)
// Wednesday 2026-12-09 12:00.
const NOW = local(2026, 12, 9, 12)
const dayButton = (date: string) => document.querySelector<HTMLButtonElement>(`[data-test="snooze-day"][data-date="${date}"]`)
const select = () => document.querySelector<HTMLSelectElement>('select')!
const confirm = () => document.querySelector<HTMLButtonElement>('[data-test="snooze-confirm"]')!
const next = () => document.querySelector<HTMLButtonElement>('[data-test="snooze-next-month"]')!
const prev = () => document.querySelector<HTMLButtonElement>('[data-test="snooze-prev-month"]')!

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] })
  vi.setSystemTime(NOW)
})
afterEach(() => {
  vi.useRealTimers()
  document.body.innerHTML = ''
})

async function mountDialog() {
  const wrapper = mount(BotItemSnoozeDialog, { attachTo: document.body })
  await flushPromises()
  return wrapper
}

describe('BotItemSnoozeDialog', () => {
  it('é um diálogo modal com o título "Adiar até", o mês e o horário', async () => {
    await mountDialog()
    const dialog = document.querySelector('[role="dialog"]')!
    expect(dialog.getAttribute('aria-modal')).toBe('true')
    const title = document.getElementById(dialog.getAttribute('aria-labelledby')!)
    expect(title?.textContent).toBe('Adiar até')
    expect(dialog.textContent).toContain('dezembro')
    expect(dialog.textContent).toContain('2026')
    expect(dialog.textContent).toContain('Horário')
  })

  it('começa em amanhã às 9h e emite esse horário ao adiar', async () => {
    const wrapper = await mountDialog()
    expect(dayButton('2026-12-10')?.getAttribute('aria-pressed')).toBe('true')
    expect(select().value).toBe(String(9 * 60))
    expect(document.querySelector('[data-test="snooze-summary"]')?.textContent).toBe(formatSnoozeTime(local(2026, 12, 10, 9).getTime(), NOW.getTime()))
    confirm().click()
    expect(wrapper.emitted('snooze')).toEqual([[local(2026, 12, 10, 9).getTime()]])
  })

  it('oferece os horários de 15 em 15 minutos', async () => {
    await mountDialog()
    const values = [...select().options].map((option) => Number(option.value))
    expect(values).toHaveLength(96)
    expect(values.every((value, index) => value === index * 15)).toBe(true)
  })

  it('escolher o dia e o horário emite o instante certo', async () => {
    const wrapper = await mountDialog()
    dayButton('2026-12-24')!.click()
    select().value = String(14 * 60 + 45)
    select().dispatchEvent(new Event('change'))
    await flushPromises()
    confirm().click()
    expect(wrapper.emitted('snooze')).toEqual([[local(2026, 12, 24, 14, 45).getTime()]])
  })

  it('9h, 14h e 18h ficam a um clique; hoje, só os que ainda não passaram', async () => {
    const wrapper = await mountDialog()
    const hour = (value: number) => document.querySelector<HTMLButtonElement>(`[data-test="snooze-hour"][data-hour="${value}"]`)!
    expect(hour(9).getAttribute('aria-pressed')).toBe('true')
    hour(18).click()
    await flushPromises()
    expect(hour(18).getAttribute('aria-pressed')).toBe('true')
    expect(select().value).toBe(String(18 * 60))
    dayButton('2026-12-09')!.click()
    await flushPromises()
    expect(hour(9).disabled).toBe(true)
    expect(hour(14).disabled).toBe(false)
    confirm().click()
    expect(wrapper.emitted('snooze')).toEqual([[local(2026, 12, 9, 18).getTime()]])
  })

  it('recusa o passado: os dias anteriores a hoje estão desligados e não mudam a escolha', async () => {
    await mountDialog()
    const yesterday = dayButton('2026-12-08')!
    expect(yesterday.disabled).toBe(true)
    yesterday.click()
    await flushPromises()
    expect(dayButton('2026-12-10')?.getAttribute('aria-pressed')).toBe('true')
    expect(dayButton('2026-12-09')?.disabled).toBe(false)
  })

  it('hoje só tem horários depois de agora', async () => {
    await mountDialog()
    dayButton('2026-12-09')!.click()
    await flushPromises()
    const values = [...select().options].map((option) => Number(option.value))
    expect(values[0]).toBe(12 * 60 + 15)
    // 9h já passou hoje: o horário rola para o primeiro livre.
    expect(select().value).toBe(String(12 * 60 + 15))
  })

  it('um horário que passa com o diálogo aberto não sai: o diálogo recalcula e não emite', async () => {
    const wrapper = await mountDialog()
    dayButton('2026-12-09')!.click()
    await flushPromises()
    expect(select().value).toBe(String(12 * 60 + 15))
    vi.setSystemTime(local(2026, 12, 9, 12, 20))
    confirm().click()
    await flushPromises()
    expect(wrapper.emitted('snooze')).toBeUndefined()
    expect(select().value).toBe(String(12 * 60 + 30))
    confirm().click()
    expect(wrapper.emitted('snooze')).toEqual([[local(2026, 12, 9, 12, 30).getTime()]])
  })

  it('recusa mais de 366 dias: o último dia é 2027-12-10 e o seguinte está desligado', async () => {
    await mountDialog()
    for (let month = 0; month < 12; month++) {
      expect(next().disabled).toBe(false)
      next().click()
      await flushPromises()
    }
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain('dezembro')
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain('2027')
    expect(dayButton('2027-12-10')?.disabled).toBe(false)
    expect(dayButton('2027-12-11')?.disabled).toBe(true)
    expect(next().disabled).toBe(true)
  })

  it('no último dia os horários vão só até a hora de agora (12h)', async () => {
    await mountDialog()
    for (let month = 0; month < 12; month++) {
      next().click()
      await flushPromises()
    }
    dayButton('2027-12-10')!.click()
    await flushPromises()
    const values = [...select().options].map((option) => Number(option.value))
    expect(values.at(-1)).toBe(12 * 60)
    expect(NOW.getTime() + SNOOZE_MAX_MS).toBe(local(2027, 12, 10, 12).getTime())
    select().value = String(12 * 60)
    select().dispatchEvent(new Event('change'))
    await flushPromises()
    expect(confirm().disabled).toBe(false)
  })

  it('o mês anterior fica desligado no mês de hoje', async () => {
    await mountDialog()
    expect(prev().disabled).toBe(true)
    next().click()
    await flushPromises()
    expect(prev().disabled).toBe(false)
  })

  it('depois da meia-noite o horário escolhido num dia que acabou rola sozinho', async () => {
    const wrapper = await mountDialog()
    dayButton('2026-12-09')!.click()
    await flushPromises()
    vi.setSystemTime(local(2026, 12, 10, 0, 5))
    vi.advanceTimersByTime(31_000)
    await flushPromises()
    confirm().click()
    const [[at]] = wrapper.emitted('snooze') as number[][]
    expect(at).toBeGreaterThan(Date.now())
  })

  it('os botões têm nome: Voltar, Adiar, mês anterior e próximo mês; cada dia tem a data por extenso', async () => {
    await mountDialog()
    expect(document.querySelector('[data-test="snooze-back"]')?.textContent).toBe('Voltar')
    expect(confirm().textContent?.trim()).toBe('Adiar')
    expect(prev().getAttribute('aria-label')).toBe('Mês anterior')
    expect(next().getAttribute('aria-label')).toBe('Próximo mês')
    expect(dayButton('2026-12-10')?.getAttribute('aria-label')).toMatch(/10 de dezembro de 2026/)
    expect(document.querySelector('select')?.getAttribute('aria-label')).toBe('Horário')
  })

  it('Voltar e Esc emitem cancel', async () => {
    const wrapper = await mountDialog()
    ;(document.querySelector('[data-test="snooze-back"]') as HTMLElement).click()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(wrapper.emitted('cancel')).toHaveLength(2)
  })

  it('o foco começa no dia escolhido, fica preso no diálogo e volta a quem abriu', async () => {
    const opener = document.createElement('button')
    document.body.append(opener)
    opener.focus()
    const wrapper = await mountDialog()
    expect(document.activeElement).toBe(dayButton('2026-12-10'))
    const focusable = [...document.querySelectorAll<HTMLElement>('[role="dialog"] button:not([disabled]), [role="dialog"] select')]
    const last = focusable.at(-1)!
    last.focus()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', cancelable: true }))
    expect(focusable).toContain(document.activeElement as HTMLElement)
    wrapper.unmount()
    expect(document.activeElement).toBe(opener)
  })

  it('as setas andam pelos dias; PageDown vai para o mês seguinte', async () => {
    await mountDialog()
    dayButton('2026-12-10')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }))
    await flushPromises()
    expect(document.activeElement).toBe(dayButton('2026-12-11'))
    dayButton('2026-12-11')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
    await flushPromises()
    expect(document.activeElement).toBe(dayButton('2026-12-18'))
    dayButton('2026-12-18')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'PageDown', bubbles: true }))
    await flushPromises()
    expect(document.activeElement).toBe(dayButton('2027-01-18'))
  })

  it('as setas não passam para um dia recusado', async () => {
    await mountDialog()
    dayButton('2026-12-10')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }))
    await flushPromises()
    expect(document.activeElement).toBe(dayButton('2026-12-10'))
  })
})
