<script setup lang="ts">
import AutomationRunDetails from '../components/automations/runs/AutomationRunDetails.vue'
import PageFrame from '../components/ui/PageFrame.vue'
import { PAGE_TITLE } from '../automations/textsPage'
import { useMinuteClock } from '../minuteClock'

// One run of an automation (RA U 6.4), at `/automacoes/runs/:runId`. The route gives `runId`.
defineProps<{ runId: string }>()
const now = useMinuteClock()
</script>

<template>
  <PageFrame :title="PAGE_TITLE" data-test="automation-run-page">
    <AutomationRunDetails :run-id="runId" :now="now" />
  </PageFrame>
</template>
