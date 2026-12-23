<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AutomationEditorDialog from '../components/automations/editor/AutomationEditorDialog.vue'
import AutomationDetail from '../components/automations/page/AutomationDetail.vue'
import AutomationList from '../components/automations/page/AutomationList.vue'
import { BTN, BTN_PRIMARY } from '../components/ui/buttonStyles'
import PageFrame from '../components/ui/PageFrame.vue'
import { lastRunKind } from '../automations/listing'
import { withAutomation } from '../automations/routes'
import { isWait } from '../automations/rows'
import { LOAD_FAILED } from '../automations/texts'
import { EDITOR_SAVED, EDITOR_UPDATED } from '../automations/textsEditor'
import {
  PAGE_LEAD_ACTIVE, PAGE_LEAD_ACTIVE_ONE, PAGE_LEAD_FAILED, PAGE_LEAD_FAILED_ONE, PAGE_LEAD_NEXT, PAGE_LEAD_PAUSED, PAGE_LEAD_PAUSED_ONE,
  PAGE_NEW, PAGE_TITLE,
} from '../automations/textsPage'
import { upcomingInline } from '../automations/when'
import { fill } from '../bots/texts'
import { useMinuteClock } from '../minuteClock'
import { useAutomationsStore } from '../stores/automations'
import { useNoticeStore } from '../stores/notice'
import type { Automation } from '../types/automations'
import { useUrlFilter } from '../urlFilter'

// The global page of the automations (RA U 6): the list with search and filters, and the detail of one at `?automation=<id>`,
// beside the list where both fit and on a screen of its own where they do not. `?bot=<id>` filters the list by a bot.
const route = useRoute()
const router = useRouter()
const store = useAutomationsStore()
const now = useMinuteClock()
const notice = useNoticeStore()

const first = (value: unknown): string | null => {
  const found = Array.isArray(value) ? value[0] : value
  return typeof found === 'string' && found !== '' ? found : null
}
const automationId = computed(() => first(route.query.automation))
const botFilter = useUrlFilter('bot')

onMounted(() => { void store.load() })

function open(id: string): void {
  void router.push(withAutomation(route.query, id))
}

function backToList(): void {
  void router.push(withAutomation(route.query, null))
}

// The editor: `create` opens it empty, `edit` on the automation of the detail. A saved automation goes into the list at once
// (`upsert` makes a reading already under way be read again, so it cannot undo this) and its detail opens.
const editor = ref<{ mode: 'create' } | { mode: 'edit'; automation: Automation } | null>(null)

// `?nova=1` (the "Criar" menu and the search) opens the empty editor; the address goes back to the list at once.
watch(() => route.query.nova, (value) => {
  if (!first(value)) return
  editor.value = { mode: 'create' }
  void router.replace(withAutomation(route.query, null))
}, { immediate: true })

function edit(): void {
  if (selected.value) editor.value = { mode: 'edit', automation: selected.value }
}

function saved(automation: Automation, created: boolean): void {
  store.upsert(automation)
  editor.value = null
  notice.show(created ? EDITOR_SAVED : EDITOR_UPDATED)
  open(automation.id)
}

const selected = computed(() => (automationId.value === null ? null : store.byId(automationId.value) ?? null))

/** What is on, what runs next and what went wrong, in one line. */
const lead = computed(() => {
  const all = store.automations.filter((automation) => !isWait(automation))
  if (!store.loaded || all.length === 0) return 'O que roda sozinho, numa agenda ou quando algo acontece.'
  const active = all.filter((automation) => automation.enabled)
  const paused = all.length - active.length
  // A wait is on the list below, among the active ones: it counts here too.
  const on = store.automations.filter((automation) => automation.enabled).length
  const counts = [
    on === 1 ? PAGE_LEAD_ACTIVE_ONE : fill(PAGE_LEAD_ACTIVE, { count: on }),
    paused === 0 ? '' : paused === 1 ? PAGE_LEAD_PAUSED_ONE : fill(PAGE_LEAD_PAUSED, { count: paused }),
  ].filter(Boolean).join(' e ')
  const next = active.filter((automation) => automation.nextRunAt !== null).sort((a, b) => a.nextRunAt! - b.nextRunAt!)[0]
  const failed = all.filter((automation) => lastRunKind(automation) === 'failed')
  return [
    `${counts}.`,
    next ? fill(PAGE_LEAD_NEXT, { name: next.name, time: upcomingInline(next.nextRunAt!, now.value) }) : '',
    failed.length === 0 ? '' : failed.length === 1 ? fill(PAGE_LEAD_FAILED_ONE, { name: failed[0]!.name }) : fill(PAGE_LEAD_FAILED, { count: failed.length }),
  ].filter(Boolean).join(' ')
})
</script>

<template>
  <PageFrame :title="PAGE_TITLE" :lead="automationId === null ? lead : undefined" data-test="automations-page">
    <template #actions>
      <button type="button" data-test="automation-new" :class="automationId === null ? BTN_PRIMARY : `${BTN} @max-4xl:hidden`" @click="editor = { mode: 'create' }">{{ PAGE_NEW }}</button>
    </template>
    <p v-if="!store.loaded && store.failed" data-test="automations-load-failed" role="alert" class="m-0 py-8 text-sm text-diff-del-fg">{{ LOAD_FAILED }}</p>
    <div v-else-if="store.loaded" class="grid min-w-0 gap-x-10" :class="{ '@4xl:grid-cols-[minmax(19rem,2fr)_minmax(0,3fr)]': automationId !== null  }">
      <AutomationList :automations="store.automations" :now="now" :bot="botFilter || null" :selected="automationId" :class="{ '@max-4xl:hidden': automationId !== null }" @open="open" @clear-bot="botFilter = ''" />
      <!-- Its own scroll: a row far down the list opens the automation without leaving the place. -->
      <div v-if="automationId !== null" class="min-w-0 self-start @4xl:sticky @4xl:top-4 @4xl:max-h-[calc(100dvh-7rem)] @4xl:overflow-y-auto @4xl:border-l @4xl:border-line @4xl:pl-10">
        <AutomationDetail :key="automationId" :automation="selected" :now="now" editable @edit="edit" @deleted="backToList" />
      </div>
    </div>
    <div v-else class="page-skeleton" aria-hidden="true"><span /><span /><span /></div>
    <!-- The page is a size container, so a fixed dialog inside it would cover the page and not the window. -->
    <Teleport to="body">
      <AutomationEditorDialog v-if="editor" :automation="editor.mode === 'edit' ? editor.automation : null" :bot-id="botFilter || null" @close="editor = null" @saved="saved" />
    </Teleport>
  </PageFrame>
</template>
