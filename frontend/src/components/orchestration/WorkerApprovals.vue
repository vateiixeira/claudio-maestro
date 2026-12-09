<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref } from 'vue'
import { ApiError } from '../../api/http'
import { useOrchestrationStore } from '../../stores/orchestration'
import WorkerApprovalCard from './WorkerApprovalCard.vue'

// The permission requests of the workers a coordinator conversation started, above the composer. The dock of the
// conversation (`WorkerDock`) keeps the store reading; this block only shows what the store holds. Nothing is shown
// while no request is open. The block has a height of its own and scrolls inside it, so the composer stays on screen.
const props = defineProps<{ sessionId: string }>()

const store = useOrchestrationStore()

const approvals = computed(() => store.docks[props.sessionId]?.approvals ?? [])
const showAll = ref(false)
const shown = computed(() => (showAll.value ? approvals.value : approvals.value.slice(0, 1)))
const waiting = computed(() => Math.max(approvals.value.length - 1, 0))

const busy = reactive(new Set<string>())
const errors = reactive<Record<string, string>>({})

// "Já respondido" outlives the card: the reread takes the request off the list, and the person would not know why.
const NOTICE_MS = 4000
const notice = ref<string | null>(null)
let noticeTimer: ReturnType<typeof setTimeout> | undefined
function say(text: string) {
  notice.value = text
  clearTimeout(noticeTimer)
  noticeTimer = setTimeout(() => { notice.value = null }, NOTICE_MS)
}
onBeforeUnmount(() => clearTimeout(noticeTimer))

async function answer(approvalId: string, decision: 'allow' | 'deny') {
  if (busy.has(approvalId)) return
  busy.add(approvalId)
  delete errors[approvalId]
  try {
    await store.answerApproval(props.sessionId, approvalId, decision)
  } catch (e) {
    // 409: answered first in the conversation of the worker (or the worker is gone). The reread has taken it off.
    if (e instanceof ApiError && e.status === 409) say('Já respondido')
    else errors[approvalId] = 'Não deu para responder agora'
  } finally {
    busy.delete(approvalId)
  }
}
</script>

<template>
  <div v-if="approvals.length || notice" data-test="worker-approvals" class="flex max-h-[38vh] flex-col gap-2 overflow-y-auto">
    <WorkerApprovalCard
      v-for="approval in shown"
      :key="approval.approvalId"
      :approval="approval"
      :busy="busy.has(approval.approvalId)"
      :error="errors[approval.approvalId] ?? null"
      @answer="(decision) => answer(approval.approvalId, decision)"
    />
    <div v-if="waiting" data-test="worker-approvals-more" class="flex items-center gap-2 px-1 text-xs text-fg-muted">
      <span>{{ waiting }} mais esperando você</span>
      <button
        type="button"
        data-test="worker-approvals-toggle"
        class="min-h-7 cursor-pointer rounded-md border border-line-strong bg-elevated px-2.5 text-xs font-medium text-fg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
        @click="showAll = !showAll"
      >{{ showAll ? 'Ocultar' : 'Mostrar' }}</button>
    </div>
    <p v-if="notice" data-test="worker-approval-notice" role="status" class="m-0 px-1 text-xs text-fg-muted">{{ notice }}</p>
  </div>
</template>
