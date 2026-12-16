<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { getSession } from '../../../api/http'
import { useEventSocket } from '../../../api/socket'
import { lookSteps } from '../../../bots/lookSteps'
import { applyConversationEvent, conversationFromSnapshot, type Conversation } from '../../../stores/conversation'
import type { WsEvent } from '../../../types/events'
import IconGithub from '../../icons/IconGithub.vue'

// The last steps of a look that is going on: the tools of its conversation, read once and followed by the socket. This is a window
// into a conversation the person did not open, so nothing here marks it as seen.
const props = defineProps<{ sessionId: string }>()

const socket = useEventSocket()
const conversation = ref<Conversation | null>(null)
const steps = computed(() => lookSteps(conversation.value?.items ?? []))

let ticket = 0
let stopFollowing: () => void = () => {}

async function read(sessionId: string, current: number, queued: WsEvent[]): Promise<void> {
  try {
    const next = conversationFromSnapshot(await getSession(sessionId))
    if (current !== ticket) return
    conversation.value = next
    // What came while the snapshot was on its way; the ones it already holds are ignored by `seq`.
    for (const event of queued.splice(0)) applyConversationEvent(conversation.value, event)
  } catch {
    // The steps are a courtesy: with no conversation the list stays empty.
  }
}

function follow(sessionId: string): void {
  stopFollowing()
  const current = ++ticket
  conversation.value = null
  const queued: WsEvent[] = []
  const stopEvents = socket.onSession(sessionId, (event) => {
    if (current !== ticket) return
    if (conversation.value) applyConversationEvent(conversation.value, event)
    else queued.push(event)
  })
  // Events sent while the socket was down were lost: read the conversation again.
  const stopReconnect = socket.onReconnect(() => { void read(sessionId, current, []) })
  stopFollowing = () => { ticket++; stopEvents(); stopReconnect() }
  void read(sessionId, current, queued)
}

watch(() => props.sessionId, follow, { immediate: true })
onBeforeUnmount(() => stopFollowing())
</script>

<template>
  <ul data-test="look-steps" class="m-0 flex list-none flex-col gap-0.5 p-0 pl-1.5">
    <li
      v-for="step in steps"
      :key="step.id"
      data-test="look-step"
      :data-state="step.state"
      class="flex h-6 items-center gap-1.5 text-xs text-fg-muted"
    >
      <svg
        v-if="step.state === 'running'"
        width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round"
        class="shrink-0 text-primary motion-safe:animate-spin" aria-hidden="true"
      ><path d="M12 3a9 9 0 1 1-9 9" /></svg>
      <svg
        v-else-if="step.state === 'done'"
        width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"
        class="shrink-0 text-fg-subtle" aria-hidden="true"
      ><path d="M20 6 9 17l-5-5" /></svg>
      <svg
        v-else
        width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"
        class="shrink-0 text-diff-del-fg" aria-hidden="true"
      ><path d="M18 6 6 18M6 6l12 12" /></svg>
      <IconGithub v-if="step.github" data-test="look-step-github" :size="12" class="text-fg-subtle" />
      <span :title="step.label" class="min-w-0 truncate font-mono">{{ step.label }}</span>
    </li>
  </ul>
</template>
