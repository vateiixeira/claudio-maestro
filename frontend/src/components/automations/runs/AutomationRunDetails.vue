<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { getRun } from '../../../api/automations'
import { ApiError, errorMessage } from '../../../api/http'
import { automationsRoute } from '../../../automations/routes'
import { OPEN_AUTOMATION, RUN_FAILURE_FALLBACK, RUN_STATUS, TRIGGER_LABEL } from '../../../automations/texts'
import { DETAIL_GO_BACK } from '../../../automations/textsPage'
import {
  RUN_ANSWERED_IN_CHAT, RUN_FAILED, RUN_LATEST_OUTPUT, RUN_NO_OUTPUT, RUN_NOTHING_TO_TELL, RUN_NOT_FOUND, RUN_OUTPUT, RUN_OUTPUT_TRUNCATED, RUN_PRECHECK,
  RUN_PRECHECK_EXIT, RUN_PRECHECK_HELP, RUN_RERUN, RUN_SCHEDULED_AT, RUN_STARTED_AT, RUN_VIEW_CONVERSATION,
} from '../../../automations/textsRuns'
import { fill } from '../../../bots/texts'
import { onCodeCopyClick } from '../../../conversation/codeCopy'
import { renderMarkdown } from '../../../conversation/markdown'
import { useAutomationsStore } from '../../../stores/automations'
import type { AutomationRun } from '../../../types/automations'
import IconBack from '../../icons/IconBack.vue'
import { BTN, BTN_QUIET } from '../../ui/buttonStyles'
import GroupHeader from '../../ui/GroupHeader.vue'
import RunResultIcon from '../RunResultIcon.vue'
import { canRerun, conversationRoute, precheckFacts, runTime, runTitle, startedLate } from './display'
import { useEscapeBack } from './useEscapeBack'

// One run of an automation (RA U 6.4): when it was due and when it started, why it failed or was skipped, what its precheck said and
// the words it ended with. It reads again whenever the list of the automations does, so a run that was going shows how it ended.
const props = defineProps<{ runId: string; now: number }>()
const store = useAutomationsStore()

const run = ref<AutomationRun | null>(null)
const gone = ref(false)
const failure = ref<string | null>(null)
const rerunning = ref(false)
let ticket = 0

async function load(): Promise<void> {
  const mine = ++ticket
  try {
    const found = await getRun(props.runId)
    if (mine !== ticket) return
    run.value = found
    gone.value = false
    failure.value = null
  } catch (e) {
    if (mine !== ticket) return
    if (e instanceof ApiError && e.status === 404) {
      run.value = null
      gone.value = true
    } else {
      failure.value = errorMessage(e)
    }
  }
}

onMounted(() => { if (!store.loaded) void store.load() })
watch(() => props.runId, () => { ticket++; run.value = null; gone.value = false; failure.value = null })
watch([() => props.runId, () => store.version], () => { void load() }, { immediate: true })

const automation = computed(() => (run.value ? store.byId(run.value.automationId) : undefined))
// Esc goes back; with no page behind, to the automation (or the list, when the run is gone).
useEscapeBack(() => automationsRoute({ automation: run.value?.automationId }))

const failed = computed(() => run.value?.status === 'dispatch_failed')
const failureText = computed(() => (run.value?.error ? `${RUN_FAILED} ${run.value.error}` : RUN_FAILURE_FALLBACK))
/** The line under the title: when it was due, when it started (only when late, or when nothing says it was due) and why it came. */
const metaLine = computed(() => {
  const found = run.value
  if (!found) return ''
  const parts: string[] = []
  if (found.scheduledFor !== null) parts.push(fill(RUN_SCHEDULED_AT, { time: runTime(found.scheduledFor, props.now) }))
  if (found.startedAt !== null && (found.scheduledFor === null || startedLate(found))) parts.push(fill(RUN_STARTED_AT, { time: runTime(found.startedAt, props.now) }))
  parts.push(TRIGGER_LABEL[found.trigger])
  return parts.join(', ')
})
const precheck = computed(() => precheckFacts(run.value?.precheckResult))
const going = computed(() => run.value?.status === 'dispatching' || run.value?.status === 'dispatched')
// Safe: markdown-it runs with `html: false`, so raw HTML in the output is escaped.
const quiet = computed(() => run.value?.outputSnapshot?.trim() === 'NO_REPLY')
const outputHtml = computed(() => (run.value?.outputSnapshot && !quiet.value ? renderMarkdown(run.value.outputSnapshot) : ''))
const conversation = computed(() => (run.value ? conversationRoute(run.value, automation.value) : null))
const answeredInChat = computed(() => conversation.value !== null && automation.value?.bot?.runsIn === 'chat')

async function rerun(found: AutomationRun): Promise<void> {
  if (rerunning.value) return
  rerunning.value = true
  try {
    await store.runNow(found.automationId)
  } finally {
    rerunning.value = false
  }
}

const statusTone = (status: AutomationRun['status']) => (status === 'dispatch_failed' ? 'text-diff-del-fg' : status === 'completed' ? 'text-ok' : 'text-fg-muted')
</script>

<template>
  <div v-if="gone" data-test="run-not-found" class="flex flex-col items-start gap-3 py-6">
    <p class="m-0 text-[0.9375rem] text-fg-muted">{{ RUN_NOT_FOUND }}</p>
    <RouterLink :to="automationsRoute()" data-test="run-go-back" :class="BTN">{{ DETAIL_GO_BACK }}</RouterLink>
  </div>

  <p v-else-if="run === null && failure" data-test="run-load-failed" role="alert" class="m-0 py-6 text-sm text-diff-del-fg">{{ failure }}</p>

  <article v-else-if="run" data-test="run-detail" class="flex max-w-4xl flex-col gap-7">
    <header class="flex flex-col gap-3">
      <RouterLink :to="automationsRoute({ automation: run.automationId })" data-test="run-back" :class="`${BTN_QUIET} -ml-2.5 w-fit max-w-full`"><IconBack :size="14" /><span class="truncate">{{ automation?.name ?? OPEN_AUTOMATION }}</span></RouterLink>
      <div class="flex min-w-0 flex-col gap-1.5">
        <div class="flex min-w-0 flex-wrap items-center gap-x-4 gap-y-1">
          <h2 data-test="run-title" class="m-0 min-w-0 text-[1.375rem] leading-tight font-semibold tracking-[-0.02em] text-fg [overflow-wrap:anywhere]">{{ runTitle(run, now) }}</h2>
          <span class="inline-flex items-center gap-2 text-[0.9375rem] font-medium" :class="statusTone(run.status)"><RunResultIcon :status="run.status" :size="16" /><span data-test="run-status" :data-status="run.status">{{ RUN_STATUS[run.status] }}</span></span>
        </div>
        <p data-test="run-meta" class="m-0 text-[0.9375rem] text-fg-muted">{{ metaLine }}</p>
        <p v-if="answeredInChat" data-test="run-answered-in-chat" class="m-0 text-[0.8125rem] text-fg-muted">{{ RUN_ANSWERED_IN_CHAT }}</p>
      </div>
      <div class="flex flex-wrap items-center gap-2">
        <button v-if="canRerun(run)" type="button" data-test="run-rerun" :class="BTN" :disabled="rerunning" @click="rerun(run)">{{ RUN_RERUN }}</button>
        <RouterLink v-if="conversation" :to="conversation" data-test="run-view-conversation" :class="BTN">{{ RUN_VIEW_CONVERSATION }}</RouterLink>
        <RouterLink :to="automationsRoute({ automation: run.automationId })" data-test="run-open-automation" :class="BTN">{{ OPEN_AUTOMATION }}</RouterLink>
      </div>
    </header>

    <p v-if="failed" data-test="run-failed" role="alert" class="m-0 rounded-lg bg-diff-del-bg px-3.5 py-3 text-sm text-diff-del-fg [overflow-wrap:anywhere]">{{ failureText }}</p>
    <p v-else-if="run.error" data-test="run-error" class="m-0 text-sm text-fg-muted [overflow-wrap:anywhere]">{{ run.error }}</p>

    <section v-if="precheck" data-test="run-precheck" class="flex flex-col gap-2">
      <GroupHeader data-test="run-precheck-title" :title="RUN_PRECHECK" />
      <p class="m-0 text-[0.8125rem] text-fg-muted">{{ RUN_PRECHECK_HELP }}</p>
      <p v-if="precheck.exitCode !== null" data-test="run-precheck-exit" class="m-0 text-sm text-fg">{{ fill(RUN_PRECHECK_EXIT, { code: precheck.exitCode }) }}</p>
      <p v-if="precheck.error" data-test="run-precheck-error" class="m-0 text-sm text-fg-muted [overflow-wrap:anywhere]">{{ precheck.error }}</p>
      <pre v-if="precheck.tail" data-test="run-precheck-output" tabindex="0" class="scroll-thin m-0 max-h-72 overflow-auto rounded-lg bg-panel px-3.5 py-3 font-mono text-[0.8125rem] whitespace-pre-wrap text-fg [overflow-wrap:anywhere]">{{ precheck.tail }}</pre>
    </section>

    <section data-test="run-output" class="flex flex-col gap-3">
      <GroupHeader data-test="run-output-title" :title="going ? RUN_LATEST_OUTPUT : RUN_OUTPUT" />
      <div v-if="outputHtml" data-test="run-output-body" class="markdown max-w-[72ch] text-[0.9375rem] leading-[1.6]" @click="onCodeCopyClick" v-html="outputHtml" />
      <p v-else data-test="run-no-output" class="m-0 text-sm text-fg-muted">{{ quiet ? RUN_NOTHING_TO_TELL : RUN_NO_OUTPUT }}</p>
      <p v-if="run.outputTruncated" data-test="run-output-truncated" class="m-0 text-[0.8125rem] text-fg-muted">{{ RUN_OUTPUT_TRUNCATED }}</p>
    </section>
  </article>

  <div v-else class="page-skeleton" aria-hidden="true"><span /><span /><span /></div>
</template>
