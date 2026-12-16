import { computed } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { SESSION_ID_KEY } from '../../../../stores/changesPanel'
import type {
  AutomationFacts, AutomationNotStartedCard, AutomationResultNote, AutomationSavedCard, NoticeItem, UserItem, WaitEndedCard,
} from '../../../../types/conversation'
import { AUTOMATION_RUN_ROUTE, AUTOMATION_RUN_PATH, AUTOMATIONS_PATH, AUTOMATIONS_ROUTE } from '../../../../automations/routes'

// Payloads as the backend writes them (`service.py:_saved_card`, `bot_runs.py:_add_note`, `BotNotices._card`, `BotWaitEnds._write_card`).

export const NOW = new Date(2026, 11, 16, 14, 0, 0).getTime()

export function facts(overrides: Partial<AutomationFacts> = {}): AutomationFacts {
  return {
    id: 'a1', name: 'Resumo diário', dtstart: 1_790_000_000_000, rrule: 'FREQ=DAILY;BYHOUR=8;BYMINUTE=30', on: null, botId: 'b1',
    once: null, ...overrides,
  }
}

export function savedItem(
  overrides: { kind?: 'created' | 'updated'; automation?: Partial<AutomationFacts>; at?: number | null; id?: string } = {},
): NoticeItem {
  const card: AutomationSavedCard = {
    presentation: 'automation-saved', kind: overrides.kind ?? 'created',
    automation: facts({ enabled: true, nextRunAt: NOW + 3_600_000, timezone: 'America/Sao_Paulo', ...overrides.automation }),
  }
  return {
    type: 'notice', id: overrides.id ?? 'automation-card:automation-saved:a1:x', level: 'info', text: 'Automação criada: Resumo diário',
    at: overrides.at === undefined ? Math.floor(NOW / 1000) : overrides.at, presentation: 'automation-saved', automation_card: card,
  }
}

export function notStartedItem(overrides: { automation?: Partial<AutomationFacts>; error?: string; text?: string; runId?: string } = {}): NoticeItem {
  const runId = overrides.runId ?? 'r1'
  const card: AutomationNotStartedCard = {
    presentation: 'automation-run-not-started',
    run: {
      runId, automation: facts({ once: { by: NOW }, ...overrides.automation }), trigger: 'scheduled', instructionsLength: 30, scheduledFor: NOW,
    },
    error: overrides.error ?? 'O bot está pausado.', text: overrides.text ?? 'Confira os PRs abertos.', at: NOW,
  }
  return {
    type: 'notice', id: `automation-card:not-started:${runId}`, level: 'info', text: 'Resumo diário não começou',
    at: Math.floor(NOW / 1000), presentation: 'automation-run-not-started', automation_card: card,
  }
}

export function waitEndedItem(
  ending: WaitEndedCard['ending'], automation: Partial<AutomationFacts> = {},
): NoticeItem {
  const card: WaitEndedCard = {
    presentation: 'wait-ended', ending, automation: facts({ once: { by: NOW }, ...automation }), at: ending.at,
  }
  return {
    type: 'notice', id: 'automation-card:wait-ended:a1', level: 'info', text: 'A espera terminou', at: Math.floor(NOW / 1000),
    presentation: 'wait-ended', automation_card: card,
  }
}

export function resultItem(overrides: Partial<AutomationResultNote> = {}): NoticeItem {
  const note: AutomationResultNote = {
    automationId: 'a1', automationName: 'Resumo diário', botName: 'Zeca', runId: 'r1', sessionId: 's9', trigger: 'schedule',
    outcome: 'finished', result: 'Tudo **certo** hoje.', at: NOW, ...overrides,
  }
  return {
    type: 'notice', id: 'automation-result:r1', level: 'info', text: 'Resumo diário terminou: Tudo certo hoje.',
    at: Math.floor(NOW / 1000), presentation: 'automation-result', automation_result: note,
  }
}

export function runItem(
  origin: Partial<NonNullable<Extract<UserItem['origin'], { kind: 'automation_run' }>>> = {}, overrides: Partial<UserItem> = {},
): UserItem {
  return {
    type: 'user', id: 'user-m1', text: 'Resuma os PRs abertos.\nSeja breve.', at: Math.floor(NOW / 1000),
    origin: {
      kind: 'automation_run', runId: 'r1', automationId: 'a1', name: 'Resumo diário', trigger: 'scheduled', scheduledFor: NOW,
      dispatchedAt: NOW + 5_000, ...origin,
    },
    ...overrides,
  }
}

export function makeRouter() {
  const page = { template: '<div />' }
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: page },
      { path: AUTOMATIONS_PATH, name: AUTOMATIONS_ROUTE, component: page },
      { path: AUTOMATION_RUN_PATH, name: AUTOMATION_RUN_ROUTE, component: page },
    ],
  })
}

/** What a chat provides to its lines: the id of the conversation. */
export const inChat = (sessionId = 'chat1') => ({ [SESSION_ID_KEY as symbol]: computed(() => sessionId) })
