<script setup lang="ts">
import { computed, inject, ref } from 'vue'
import { MESSAGE_FOCUS_KEY } from '../../conversation/find'
import { MAIL_ROWS, senderLabel, typeWord } from '../../orchestration/mail'
import { SESSION_ID_KEY } from '../../stores/changesPanel'
import { useOrchestrationStore } from '../../stores/orchestration'
import type { UserItem } from '../../types/conversation'

defineOptions({ inheritAttrs: false })

// A card of the mail of agents that the orchestration handed to this conversation (a worker's report, a question of the
// coordinator): one compact row per message, with the arrow to read the whole card. It is not something the person
// typed, so it has no bubble on the right.
const props = defineProps<{ item: UserItem }>()

const store = useOrchestrationStore()
const sessionId = inject(SESSION_ID_KEY, null)
const focus = inject(MESSAGE_FOCUS_KEY, ref<string | null>(null))
const highlighted = computed(() => focus.value === props.item.id)

const messages = computed(() => props.item.origin?.messages ?? [])
const shown = computed(() => messages.value.slice(0, MAIL_ROWS))
const hidden = computed(() => Math.max(messages.value.length - MAIL_ROWS, 0))
const pointer = computed(() => props.item.origin?.pointer === true)

// The Task a worker is working on, by dispatch; only the dock of the coordinator conversation knows it.
const titles = computed(() => new Map((sessionId ? store.docks[sessionId.value]?.rows ?? [] : []).map((row) => [row.dispatchId, row.title])))
const sender = (from: string) => senderLabel(from, (id) => titles.value.get(id))

const open = ref(false)
const panelId = computed(() => `agent-mail-${props.item.id}`)
</script>

<template>
  <div
    v-bind="$attrs"
    data-test="agent-mail-row"
    :data-item-id="item.id"
    :data-highlighted="highlighted ? 'true' : undefined"
    tabindex="-1"
    class="flex w-full flex-col gap-1 rounded-lg border border-line bg-card/60 px-3 py-1.5 text-xs outline-none"
    :class="highlighted ? 'ring-2 ring-primary' : ''"
  >
    <span class="sr-only">Correio de agente:</span>
    <div v-for="(message, index) in shown" :key="message.id" data-test="agent-mail-message" class="flex min-h-6 items-center gap-2">
      <span data-test="agent-mail-sender" class="max-w-[14rem] shrink-0 truncate font-medium text-fg">{{ sender(message.from) }}</span>
      <span data-test="agent-mail-type" class="shrink-0 rounded border border-line-strong px-1.5 text-[0.6875rem] leading-4 text-fg-muted">{{ typeWord(message.type) }}</span>
      <span class="min-w-0 grow truncate text-fg-muted">
        <span data-test="agent-mail-subject" class="text-fg">{{ message.subject }}</span>
        <template v-if="message.first_line">{{ ' · ' }}<span data-test="agent-mail-first-line">{{ message.first_line }}</span></template>
      </span>
      <button
        v-if="index === 0"
        type="button"
        data-test="agent-mail-toggle"
        :aria-expanded="open"
        :aria-controls="panelId"
        :aria-label="open ? 'Recolher o cartão' : 'Ler o cartão inteiro'"
        :title="open ? 'Recolher o cartão' : 'Ler o cartão inteiro'"
        class="flex size-6 shrink-0 cursor-pointer items-center justify-center rounded border-none bg-transparent text-fg-muted hover:bg-elevated hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
        @click="open = !open"
      >
        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" class="transition-transform" :class="open ? 'rotate-180' : ''" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
      </button>
    </div>
    <p v-if="hidden" data-test="agent-mail-more" class="m-0 text-fg-subtle">+{{ hidden }} · {{ messages.length }} mensagens</p>
    <p v-if="pointer" data-test="agent-mail-pointer" class="m-0 text-fg-subtle">Mensagem grande demais para o chat: o agente lê com check</p>
    <pre
      v-if="open"
      :id="panelId"
      data-test="agent-mail-text"
      class="m-0 max-h-72 overflow-auto rounded-md border border-line bg-bg px-3 py-2 font-mono text-xs leading-relaxed whitespace-pre-wrap break-words text-fg"
    >{{ item.text }}</pre>
  </div>
</template>
