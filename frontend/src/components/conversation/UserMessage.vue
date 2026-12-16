<script setup lang="ts">
import { computed, inject, ref } from 'vue'
import { MESSAGE_FOCUS_KEY } from '../../conversation/find'
import { localImagesFor } from '../../conversation/localImages'
import { fill } from '../../bots/texts'
import { KICKOFF_AGAIN, KICKOFF_CREATED, QUEUED_LABEL } from '../../bots/textsChat'
import type { Attachment, UserItem } from '../../types/conversation'
import AgentMailRow from '../orchestration/AgentMailRow.vue'
import AutomationRunRow from '../automations/chat/AutomationRunRow.vue'
import BashPane from './BashPane.vue'
import BotContextLine from './BotContextLine.vue'
import TerminalRunBox from './TerminalRunBox.vue'
import WorkHeader from './WorkHeader.vue'

defineOptions({ inheritAttrs: false })
// `kickoffAgain` and `botName`: in a bot's chat, a kickoff after the first one says the setup restarted, by the bot's name.
const props = defineProps<{ item: UserItem; kickoffAgain?: boolean; botName?: string }>()
const hasBubble = computed(() => props.item.text || props.item.images?.length || props.item.terminal_snippets?.length)
const KNOWN_NOTES = ['soul', 'memory']
// What the notes before the words said, by kind: a line each, above the bubble (alone when there are no words).
const notes = computed(() => (props.item.bot_notes ?? []).filter((kind) => KNOWN_NOTES.includes(kind)))
const kickoffText = computed(() => (props.kickoffAgain ? fill(KICKOFF_AGAIN, { name: props.botName ?? 'O bot' }) : KICKOFF_CREATED))
// Thumbnails exist only for images sent from this tab; the history keeps type and size.
const previews = computed(() => localImagesFor(props.item.id))
// The search took the user here: the message is marked for a moment.
const focus = inject(MESSAGE_FOCUS_KEY, ref<string | null>(null))
const highlighted = computed(() => focus.value === props.item.id)

function subtype(mediaType: string | null): string {
  return (mediaType ?? '').split('/')[1]?.split('+')[0] ?? ''
}

function size(bytes: number | null): string {
  if (bytes == null) return ''
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`
  return `${(bytes / (1024 * 1024)).toLocaleString('pt-BR', { maximumFractionDigits: 1 })} MB`
}

/** "Imagem · png · 120 KB" or "Documento PDF". */
function label(attachment: Attachment): string {
  const kind = subtype(attachment.media_type)
  if (attachment.type === 'document') return kind ? `Documento ${kind.toUpperCase()}` : 'Documento'
  return ['Imagem', kind, size(attachment.size)].filter(Boolean).join(' · ')
}
</script>

<template>
  <!-- Output of a command run in the terminal: like Claude's own actions, on the left and without the bubble. -->
  <TerminalRunBox
    v-bind="$attrs"
    v-if="item.terminal_run"
    :run="item.terminal_run"
    :data-item-id="item.id"
    :data-highlighted="highlighted ? 'true' : undefined"
    tabindex="-1"
    class="w-full"
    :class="highlighted ? 'ring-2 ring-primary' : ''"
  />
  <!-- The mail of agents (a card the orchestration handed over) is not the person's message: a compact row on the left. -->
  <AgentMailRow v-else-if="item.origin?.kind === 'orchestration'" v-bind="$attrs" :item="item" />
  <!-- The prompt a run of an automation sent is the Maestro's, not the person's: a line "Agendada · nome", not a bubble. -->
  <AutomationRunRow v-else-if="item.origin?.kind === 'automation_run'" v-bind="$attrs" :item="item" />
  <!-- The message that starts a bot's setup is the Maestro's, not the person's: a line, no bubble. -->
  <p
    v-else-if="item.kickoff"
    v-bind="$attrs"
    data-test="kickoff-line"
    :data-item-id="item.id"
    class="m-0 flex items-center gap-3 text-xs text-fg-subtle"
  >
    <span aria-hidden="true" class="h-px grow bg-line" />
    <span>{{ kickoffText }}</span>
    <span aria-hidden="true" class="h-px grow bg-line" />
  </p>
  <!-- Like a messenger: what the user sends sits on the right, the model's replies on the left. -->
  <template v-else>
  <div v-if="notes.length" v-bind="hasBubble ? {} : $attrs" data-test="bot-context-lines" class="flex w-full flex-col items-end gap-0.5" :class="hasBubble ? 'mb-1.5' : ''">
    <BotContextLine v-for="kind in notes" :key="kind" :kind="kind" />
  </div>
  <div v-if="hasBubble" v-bind="$attrs" data-test="user-message-row" class="flex w-full justify-end pl-10">
    <div
      data-test="user-message-card"
      :data-item-id="item.id"
      tabindex="-1"
      :data-highlighted="highlighted ? 'true' : undefined"
      class="flex max-w-[72ch] min-w-0 flex-col items-end gap-2 rounded-2xl rounded-br-md border border-primary/25 bg-primary-tint px-3.5 py-2.5 outline-none"
      :class="[highlighted ? 'ring-2 ring-primary' : '', item.pending ? 'opacity-60' : '']"
    >
      <span class="sr-only">Você:</span>
      <div
        v-for="(snippet, index) in item.terminal_snippets"
        :key="index"
        data-test="terminal-snippet"
        class="min-w-0 self-stretch overflow-hidden rounded-lg border border-line bg-panel text-left"
      >
        <WorkHeader kind="bash" label="Trecho do terminal" desc="" status="idle" class="[&_.cap]:w-auto" />
        <BashPane label="OUT" name="Trecho do terminal" copy-label="Copiar trecho" :text="snippet" :preview="4" class="border-t border-line" />
      </div>
      <div
        v-if="item.text"
        data-test="user-message"
        class="self-stretch text-sm leading-[1.55] whitespace-pre-wrap break-words text-fg"
      >{{ item.text }}</div>
      <div v-if="previews?.length" class="flex flex-wrap justify-end gap-1.5">
        <img
          v-for="(url, index) in previews"
          :key="index"
          :src="url"
          :alt="`Imagem enviada ${index + 1}`"
          data-test="attachment-thumb"
          class="max-h-32 max-w-48 rounded-lg border border-primary/25 object-cover"
        />
      </div>
      <div v-if="item.images?.length && !previews?.length" class="flex flex-wrap justify-end gap-1">
        <span
          v-for="(attachment, index) in item.images"
          :key="index"
          data-test="attachment"
          class="rounded-md border border-primary/25 bg-surface/50 px-2 py-0.5 font-mono text-xs text-fg-muted"
        >{{ label(attachment) }}</span>
      </div>
      <span v-if="item.pending" data-test="queued-label" class="rounded border border-line-strong px-1.5 text-[0.6875rem] leading-4 text-fg-muted">{{ QUEUED_LABEL }}</span>
      <span
        v-if="item.remote"
        data-test="remote-mark"
        title="Enviada pelo Remote Control"
        class="text-xs text-fg-subtle"
      >via Remote Control</span>
    </div>
  </div>
  </template>
</template>
