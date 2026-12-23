<script setup lang="ts">
import { onMounted } from 'vue'
import AutomationRunHistory from '../components/automations/runs/AutomationRunHistory.vue'
import PageFrame from '../components/ui/PageFrame.vue'
import { LOAD_FAILED } from '../automations/texts'
import { PAGE_TITLE } from '../automations/textsPage'
import { useMinuteClock } from '../minuteClock'
import { useAutomationsStore } from '../stores/automations'

// The history of the runs of an automation (RA U 6.4), at `/automacoes/:id/runs`. The route gives `id`.
defineProps<{ id: string }>()
const store = useAutomationsStore()
const now = useMinuteClock()

onMounted(() => { void store.load() })
</script>

<template>
  <PageFrame :title="PAGE_TITLE" data-test="automation-runs-page">
    <p v-if="!store.loaded && store.failed" data-test="automations-load-failed" role="alert" class="m-0 py-8 text-sm text-diff-del-fg">{{ LOAD_FAILED }}</p>
    <AutomationRunHistory v-else-if="store.loaded" :automation-id="id" :now="now" />
    <div v-else class="page-skeleton" aria-hidden="true"><span /><span /><span /></div>
  </PageFrame>
</template>
