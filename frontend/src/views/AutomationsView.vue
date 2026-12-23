<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AutomationEditorDialog from '../components/automations/editor/AutomationEditorDialog.vue'
import AutomationDetail from '../components/automations/page/AutomationDetail.vue'
import AutomationList from '../components/automations/page/AutomationList.vue'
import { BTN } from '../components/ui/buttonStyles'
import PageFrame from '../components/ui/PageFrame.vue'
import { automationsRoute } from '../automations/routes'
import { LOAD_FAILED } from '../automations/texts'
import { EDITOR_SAVED, EDITOR_UPDATED } from '../automations/textsEditor'
import { PAGE_NEW, PAGE_TITLE } from '../automations/textsPage'
import { useMinuteClock } from '../minuteClock'
import { useAutomationsStore } from '../stores/automations'
import { useNoticeStore } from '../stores/notice'
import type { Automation } from '../types/automations'

// The global page of the automations (RA U 6): the list with search and filters, and the detail of one at `?automation=<id>`.
// `?bot=<id>` filters the list by a bot for this visit only: the pill that removes it also takes it off the address.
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
const botFilter = ref<string | null>(first(route.query.bot))
watch(() => route.query.bot, (value) => { botFilter.value = first(value) })

onMounted(() => { void store.load() })

function open(id: string): void {
  void router.push(automationsRoute({ bot: botFilter.value, automation: id }))
}

function clearBot(): void {
  botFilter.value = null
  if (first(route.query.bot) !== null) void router.replace(automationsRoute({ automation: automationId.value }))
}

function backToList(): void {
  void router.push(automationsRoute({ bot: botFilter.value }))
}

// The editor: `create` opens it empty, `edit` on the automation of the detail. A saved automation goes into the list at once
// (`upsert` makes a reading already under way be read again, so it cannot undo this) and its detail opens.
const editor = ref<{ mode: 'create' } | { mode: 'edit'; automation: Automation } | null>(null)

// `?nova=1` (the "Criar" menu and the search) opens the empty editor; the address goes back to the list at once.
watch(() => route.query.nova, (value) => {
  if (!first(value)) return
  editor.value = { mode: 'create' }
  void router.replace(automationsRoute({ bot: botFilter.value }))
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
</script>

<template>
  <PageFrame :title="PAGE_TITLE" data-test="automations-page">
    <template v-if="automationId === null" #actions>
      <button type="button" data-test="automation-new" :class="BTN" @click="editor = { mode: 'create' }">{{ PAGE_NEW }}</button>
    </template>
    <p v-if="!store.loaded && store.failed" data-test="automations-load-failed" role="alert" class="m-0 py-8 text-center text-sm text-diff-del-fg">{{ LOAD_FAILED }}</p>
    <template v-else-if="store.loaded">
      <AutomationDetail v-if="automationId !== null" :automation="selected" :now="now" editable @edit="edit" @deleted="backToList" />
      <AutomationList v-else :automations="store.automations" :now="now" :bot="botFilter" @open="open" @clear-bot="clearBot" />
    </template>
    <!-- To <body>: the page is a size container, which would make it the frame of a fixed dialog. -->
    <Teleport to="body">
      <AutomationEditorDialog
        v-if="editor"
        :automation="editor.mode === 'edit' ? editor.automation : null"
        :bot-id="botFilter"
        @close="editor = null"
        @saved="saved"
      />
    </Teleport>
  </PageFrame>
</template>
