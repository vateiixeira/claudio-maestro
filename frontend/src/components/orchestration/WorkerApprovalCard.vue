<script setup lang="ts">
import { nextTick, onMounted, ref, watch } from 'vue'
import type { DockApproval } from '../../types/api'

// One permission request of a worker. The buttons are the ones of the permission card of the conversation.
const props = defineProps<{ approval: DockApproval; busy: boolean; error: string | null }>()
defineEmits<{ answer: [decision: 'allow' | 'deny'] }>()

const expanded = ref(false)
const detail = ref<HTMLElement | null>(null)
const overflowing = ref(false)

// The detail is cut at six lines; the button shows only when something is hidden (or likely is: a text with that many
// line breaks, or that long, when the layout cannot be measured).
const LINES = 6
const LONG = 400
function measure() {
  const el = detail.value
  if (!el || expanded.value) return
  const text = props.approval.detail ?? ''
  overflowing.value = el.scrollHeight > el.clientHeight + 1 || text.split('\n').length > LINES || text.length > LONG
}
onMounted(measure)
watch(() => props.approval.detail, async () => { await nextTick(); measure() })
</script>

<template>
  <div data-test="worker-approval-card" class="flex flex-col gap-2.5 rounded-xl border border-secondary/50 bg-panel p-3">
    <div class="flex items-start gap-2">
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" class="mt-0.5 shrink-0 text-secondary" aria-hidden="true"><path d="M12 3 2 20h20L12 3z" /><line x1="12" y1="10" x2="12" y2="14" /><line x1="12" y1="17" x2="12" y2="17.01" /></svg>
      <div class="flex min-w-0 grow flex-col">
        <span class="font-semibold text-secondary-soft">{{ approval.title || 'Um worker pede permissão' }}</span>
        <span v-if="approval.taskTitle" data-test="worker-approval-task" class="truncate text-xs text-fg-muted">{{ approval.taskTitle }}</span>
      </div>
      <span v-if="approval.tool" class="shrink-0 font-mono text-xs text-secondary-soft">{{ approval.tool }}</span>
    </div>
    <div v-if="approval.detail" class="flex flex-col items-start gap-1">
      <!-- The frame has the padding; the clamp is on the text inside it, or a piece of the seventh line shows in the padding. -->
      <div
        data-test="worker-approval-detail-frame"
        class="w-full rounded-md border border-line bg-bg px-3 py-2"
        :class="expanded ? 'max-h-60 overflow-auto' : ''"
      >
        <pre
          ref="detail"
          data-test="worker-approval-detail"
          class="m-0 font-mono text-xs leading-relaxed whitespace-pre-wrap break-all text-fg"
          :class="expanded ? '' : 'line-clamp-6 overflow-hidden'"
        >{{ approval.detail }}</pre>
      </div>
      <button
        v-if="overflowing"
        type="button"
        data-test="worker-approval-detail-toggle"
        class="min-h-7 cursor-pointer border-0 bg-transparent p-0 text-xs text-fg-muted hover:text-fg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
        @click="expanded = !expanded"
      >{{ expanded ? 'Mostrar menos' : 'Mostrar mais' }}</button>
    </div>
    <p v-if="approval.reason" data-test="worker-approval-reason" class="m-0 text-xs text-secondary-soft">Motivo: {{ approval.reason }}</p>
    <p v-if="error" data-test="worker-approval-error" role="alert" class="m-0 text-sm text-diff-del-fg">{{ error }}</p>
    <div class="flex gap-2">
      <button
        type="button"
        data-test="worker-approval-allow"
        class="h-11 grow cursor-pointer rounded-lg border-none bg-secondary text-sm font-semibold text-secondary-fg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-60"
        :disabled="busy"
        @click="$emit('answer', 'allow')"
      >Permitir</button>
      <button
        type="button"
        data-test="worker-approval-deny"
        class="h-11 grow cursor-pointer rounded-lg border border-secondary/50 bg-transparent text-sm font-medium text-secondary-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-60"
        :disabled="busy"
        @click="$emit('answer', 'deny')"
      >Negar</button>
    </div>
  </div>
</template>
