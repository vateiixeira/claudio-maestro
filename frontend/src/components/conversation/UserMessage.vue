<script setup lang="ts">
import { computed, inject, ref } from 'vue'
import { MESSAGE_FOCUS_KEY } from '../../conversation/find'
import { clockTime } from '../../conversation/days'
import { localImagesFor } from '../../conversation/localImages'
import { fill } from '../../bots/texts'
import { KICKOFF_AGAIN, KICKOFF_CREATED, QUEUED_LABEL } from '../../bots/textsChat'
import type { Attachment, UserItem } from '../../types/conversation'
import AgentMailRow from '../orchestration/AgentMailRow.vue'
import AutomationReportRow from '../automations/chat/AutomationReportRow.vue'
import AutomationRunRow from '../automations/chat/AutomationRunRow.vue'
import BashPane from './BashPane.vue'
import BotContextLine from './BotContextLine.vue'
import FoldText from './FoldText.vue'
import TerminalRunBox from './TerminalRunBox.vue'
import WorkHeader from './WorkHeader.vue'

defineOptions({ inheritAttrs: false })
// `kickoffAgain` and `botName`: in a bot's chat, a kickoff after the first one says the setup restarted, by the bot's name.
// `joined`: the message before it is also the person's, with nothing between them.
const props = defineProps<{ item: UserItem; kickoffAgain?: boolean; botName?: string; joined?: boolean }>()
const emit = defineEmits<{ reuse: [text: string] }>()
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
  return ['Imagem', kind, size(attachment.size)].filter(Boolean).join(', ')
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
  <!-- What a run said, told to the bot's Home Chat: a line "Resultado de nome", not a bubble. -->
  <AutomationReportRow v-else-if="item.origin?.kind === 'automation_result'" v-bind="$attrs" :item="item" />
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
  <!-- What the person sent sits on the right, in a bubble of its own: as wide as its words, with the time on the last line when it fits. -->
  <template v-else>
  <div v-if="notes.length" v-bind="hasBubble ? {} : $attrs" data-test="bot-context-lines" class="flex w-full flex-col items-end gap-0.5" :class="hasBubble ? 'mb-1.5' : ''">
    <BotContextLine v-for="kind in notes" :key="kind" :kind="kind" />
  </div>
  <!-- The button comes after the message for the keyboard and the screen reader, and is drawn before it. -->
  <div v-if="hasBubble" v-bind="$attrs" data-test="user-message-row" class="group/ask flex w-full flex-row-reverse items-end gap-1.5">
    <div
      data-test="user-message-card"
      :data-item-id="item.id"
      tabindex="-1"
      :data-highlighted="highlighted ? 'true' : undefined"
      class="flex max-w-[min(68ch,84%)] min-w-0 flex-wrap items-end justify-end gap-x-3 gap-y-2 rounded-2xl rounded-br-sm px-3.5 py-2.5 outline-none sm:max-w-[min(68ch,78%)] sm:px-4"
      :class="[joined ? 'rounded-tr-sm' : '', highlighted ? 'ring-2 ring-primary ring-offset-4 ring-offset-surface' : '', item.pending ? 'border border-dashed border-line-strong' : 'bg-own']"
    >
      <span class="sr-only">Você:</span>
      <FoldText v-if="item.text" :height="280" more="Ler o pedido inteiro" class="max-w-full grow">
        <div data-test="user-message" class="text-[0.9375rem] leading-[1.55] break-words whitespace-pre-wrap text-fg">{{ item.text }}</div>
      </FoldText>
      <div
        v-for="(snippet, index) in item.terminal_snippets"
        :key="index"
        data-test="terminal-snippet"
        class="min-w-0 basis-full overflow-hidden rounded-lg border border-line bg-panel text-left"
      >
        <WorkHeader kind="bash" label="Trecho do terminal" desc="" status="idle" class="[&_.cap]:w-auto" />
        <BashPane label="Trecho" name="Trecho do terminal" copy-label="Copiar trecho" :text="snippet" :preview="4" class="border-t border-line" />
      </div>
      <div v-if="previews?.length" class="flex min-w-0 basis-full flex-wrap justify-end gap-2">
        <img
          v-for="(url, index) in previews"
          :key="index"
          :src="url"
          :alt="`Imagem enviada ${index + 1}`"
          data-test="attachment-thumb"
          class="max-h-40 max-w-full rounded-lg object-cover sm:max-w-60"
        />
      </div>
      <div v-if="item.images?.length && !previews?.length" class="flex min-w-0 basis-full flex-wrap justify-end gap-1.5">
        <span
          v-for="(attachment, index) in item.images"
          :key="index"
          data-test="attachment"
          class="rounded-md border border-line-strong px-2 py-0.5 text-xs text-fg-muted"
        >{{ label(attachment) }}</span>
      </div>
      <div v-if="item.at || item.pending || item.remote" data-test="message-meta" class="ml-auto flex shrink-0 items-center gap-2 text-xs leading-5 text-fg-muted">
        <span v-if="item.remote" data-test="remote-mark" title="Enviada pelo Remote Control">pelo app do celular</span>
        <span v-if="item.pending" data-test="queued-label" >{{ QUEUED_LABEL }}</span>
        <time v-if="item.at" data-test="message-time" class="tabular-nums">{{ clockTime(item.at) }}</time>
      </div>
    </div>
    <button v-if="item.text && !item.pending" type="button" data-test="reuse-message" title="Pôr este texto no campo" aria-label="Usar de novo" class="flex h-9 shrink-0 cursor-pointer items-center justify-center gap-1.5 rounded-lg border-0 bg-transparent px-2.5 text-[0.8125rem] font-medium text-fg-muted opacity-0 transition-opacity group-focus-within/ask:opacity-100 group-hover/ask:opacity-100 hover:bg-card hover:text-fg focus-visible:opacity-100 focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:h-11 max-sm:w-9 max-sm:px-0 pointer-coarse:max-sm:w-11 [@media(hover:none)]:opacity-100" @click="emit('reuse', item.text)">
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="shrink-0" aria-hidden="true"><path d="M9 14 4 9l5-5" /><path d="M4 9h10a6 6 0 0 1 6 6v5" /></svg>
      <span class="max-sm:hidden">Usar de novo</span>
    </button>
  </div>
  </template>
</template>
