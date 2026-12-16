<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AutomationDetail from '../components/automations/page/AutomationDetail.vue'
import AutomationList from '../components/automations/page/AutomationList.vue'
import { BTN } from '../components/ui/buttonStyles'
import PageFrame from '../components/ui/PageFrame.vue'
import { automationsRoute } from '../automations/routes'
import { LOAD_FAILED } from '../automations/texts'
import { PAGE_NEW, PAGE_TITLE } from '../automations/textsPage'
import { useMinuteClock } from '../minuteClock'
import { useAutomationsStore } from '../stores/automations'

// The global page of the automations (RA U 6): the list with search and filters, and the detail of one at `?automation=<id>`.
// `?bot=<id>` filters the list by a bot for this visit only: the pill that removes it also takes it off the address.
const route = useRoute()
const router = useRouter()
const store = useAutomationsStore()
const now = useMinuteClock()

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

const selected = computed(() => (automationId.value === null ? null : store.byId(automationId.value) ?? null))
</script>

<template>
  <PageFrame :title="PAGE_TITLE" data-test="automations-page">
    <template v-if="automationId === null" #actions>
      <!-- The editor of the automations is wired in the next task: until then the button is there and off. -->
      <button type="button" data-test="automation-new" :class="BTN" disabled>{{ PAGE_NEW }}</button>
    </template>
    <p v-if="!store.loaded && store.failed" data-test="automations-load-failed" role="alert" class="m-0 py-8 text-center text-sm text-diff-del-fg">{{ LOAD_FAILED }}</p>
    <template v-else-if="store.loaded">
      <AutomationDetail v-if="automationId !== null" :automation="selected" :now="now" @deleted="backToList" />
      <AutomationList v-else :automations="store.automations" :now="now" :bot="botFilter" @open="open" @clear-bot="clearBot" />
    </template>
  </PageFrame>
</template>
