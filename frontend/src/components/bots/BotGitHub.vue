<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'
import { automationsRoute } from '../../automations/routes'
import { fill } from '../../bots/texts'
import {
  GITHUB, GITHUB_AUTOMATIONS, GITHUB_CONNECTED, GITHUB_CONNECTED_AS, GITHUB_COPIED, GITHUB_COPY, GITHUB_COPY_FAILED,
  GITHUB_LOADING, GITHUB_MISSING, GITHUB_NOTIFIED, GITHUB_NOTIFY, GITHUB_NOTIFY_FAILED, GITHUB_PENDING_MANY,
  GITHUB_PENDING_ONE, GITHUB_READ_ERROR, GITHUB_RECHECK, GITHUB_SIGNED_OUT, GITHUB_UNREAD, GITHUB_WATCHING,
} from '../../bots/textsGitHub'
import { useBotGitHubStore } from '../../stores/botGitHub'

const props = withDefaults(defineProps<{
  botId: string
  sessionId?: string
  offerId?: string
  connectedAtOffer?: boolean
  cannotSend?: boolean
}>(), { connectedAtOffer: undefined })
const store = useBotGitHubStore()
const entry = computed(() => store.entries.get(props.botId))
const state = computed(() => entry.value?.state)
const status = computed(() => state.value?.status)
const connected = computed(() => status.value === 'signed-in')
const watching = computed(() => state.value?.watching)
const offer = computed(() => props.sessionId !== undefined)

const noticeState = computed(() => props.offerId ? store.offers.get(props.offerId) : undefined)
const notifyDisabled = computed(() => entry.value?.busy || entry.value?.refreshing || noticeState.value !== 'eligible')
const sendError = ref(false)
const copyFeedback = ref('')
const command = 'gh auth login'
const buttonClass = 'min-h-7 cursor-pointer rounded-md border border-line-strong bg-transparent px-2 text-xs text-fg hover:bg-elevated focus-visible:outline-2 focus-visible:outline-primary aria-disabled:opacity-60'

watch(() => props.botId, (id) => { void store.load(id) }, { immediate: true })
watch([() => props.offerId, () => props.connectedAtOffer, entry], ([id, connectedAtOffer, value]) => {
  if (!id) return
  // Older offers have no creation state. Remember a disconnected reading once they are opened.
  const disconnected = !value?.busy && !!value?.state && value.state.status !== 'signed-in'
  store.rememberOffer(id, connectedAtOffer === false || (connectedAtOffer === undefined && disconnected))
}, { immediate: true })

const stateText = computed(() => {
  if (entry.value?.failed) return GITHUB_READ_ERROR
  if (!state.value) return GITHUB_LOADING
  switch (state.value.status) {
    case 'signed-in': return state.value.login ? fill(GITHUB_CONNECTED_AS, { login: state.value.login }) : GITHUB_CONNECTED
    case 'signed-out': return GITHUB_SIGNED_OUT
    case 'missing': return GITHUB_MISSING
    case 'unread': return GITHUB_UNREAD
  }
})

function recheck() {
  if (entry.value?.refreshing) return
  copyFeedback.value = ''
  void store.load(props.botId, true)
}

async function copy() {
  try {
    await navigator.clipboard.writeText(command)
    copyFeedback.value = GITHUB_COPIED
  } catch {
    copyFeedback.value = GITHUB_COPY_FAILED
  }
}

async function notifyBot() {
  const { offerId, botId, sessionId } = props
  if (!offerId || !sessionId || props.cannotSend || notifyDisabled.value || !connected.value) return
  sendError.value = false
  try {
    await store.notify(offerId, botId, sessionId)
  } catch {
    sendError.value = true
  }
}
</script>

<template>
  <div
    :data-test="offer ? 'github-offer' : 'github-settings'"
    class="flex flex-col gap-2 text-sm"
    :class="offer ? 'rounded-lg border border-line bg-card/60 px-3 py-2' : 'py-3'"
  >
    <strong v-if="offer" class="font-medium text-fg">{{ GITHUB }}</strong>
    <p data-test="github-status" role="status" class="m-0 break-words text-fg-muted">{{ stateText }}</p>

    <div v-if="watching && !offer" class="flex flex-col gap-1 text-xs text-fg-muted">
      <p data-test="github-watching" class="m-0">
        {{ GITHUB_WATCHING }} · {{ watching.prs }} {{ watching.prs === 1 ? 'PR' : 'PRs' }} ·
        {{ watching.issues }} {{ watching.issues === 1 ? 'issue' : 'issues' }} ·
        {{ watching.runs }} {{ watching.runs === 1 ? 'run' : 'runs' }}
      </p>
      <p v-if="watching.unknown" class="m-0">{{ watching.unknown === 1 ? GITHUB_PENDING_ONE : fill(GITHUB_PENDING_MANY, { count: watching.unknown }) }}</p>
      <RouterLink :to="automationsRoute({ bot: botId })" class="w-fit rounded text-info-soft underline focus-visible:outline-2 focus-visible:outline-primary">
        {{ GITHUB_AUTOMATIONS }}
      </RouterLink>
    </div>

    <div class="flex flex-wrap items-center gap-2">
      <template v-if="state && !connected">
        <code class="rounded bg-bg px-2 py-1 text-xs text-fg">{{ command }}</code>
        <button type="button" :class="buttonClass" @click="copy">{{ GITHUB_COPY }}</button>
      </template>
      <button
        type="button"
        :class="buttonClass"
        :aria-disabled="entry?.refreshing ?? false"
        @click="recheck"
      >{{ GITHUB_RECHECK }}</button>
      <button
        v-if="offer && !cannotSend && connected && noticeState"
        type="button"
        :class="buttonClass"
        :aria-disabled="notifyDisabled"
        @click="notifyBot"
      >{{ noticeState === 'sent' ? GITHUB_NOTIFIED : GITHUB_NOTIFY }}</button>
    </div>
    <p v-if="entry?.refreshing && state" role="status" class="m-0 text-xs text-fg-muted">{{ GITHUB_LOADING }}</p>
    <p v-if="copyFeedback" role="status" class="m-0 text-xs text-fg-muted">{{ copyFeedback }}</p>
    <p v-if="sendError" role="alert" class="m-0 text-xs text-diff-del-fg">{{ GITHUB_NOTIFY_FAILED }}</p>
  </div>
</template>
