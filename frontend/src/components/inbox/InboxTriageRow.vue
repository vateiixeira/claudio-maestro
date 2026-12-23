<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { RouterLink, type RouteLocationRaw } from 'vue-router'
import ConversationRow from '../conversation/ConversationRow.vue'
import { BTN, BTN_QUIET } from '../ui/buttonStyles'
import { botRoute } from '../../bots/routes'
import { usePendingDecision } from '../../conversation/pendingDecision'
import type { Session } from '../../types/api'

// A row of the "Aguardando você" list of the Caixa: an option of the listbox. A pending tool permission is answered right
// here, under the command it asks to run; a question or a plan is answered in the conversation, so it gets the way there.
const props = defineProps<{ session: Session; focused: boolean }>()
const emit = defineEmits<{ error: [message: string] }>()

const decision = usePendingDecision(() => props.session)
const verdict = ref<'allow_once' | 'deny' | null>(null)

const canDecide = () => props.session.pending_kind === 'tool' && decision.pending.value != null && !decision.answered.value

/** Answer the pending tool permission. Resolves true when it was answered (here or somewhere else). */
async function decide(choice: 'allow_once' | 'deny'): Promise<boolean> {
  if (!canDecide()) return false
  await decision.decide(choice)
  if (decision.answered.value) verdict.value = choice
  return decision.answered.value
}

const asksTool = computed(() => props.session.pending_kind === 'tool' && decision.pending.value != null && !decision.answered.value)
const answerElsewhere = computed(() => {
  if (props.session.pending_kind === 'question') return { text: 'Responder', label: `Responder a pergunta em ${props.session.title}` }
  if (props.session.pending_kind === 'plan') return { text: 'Ver o plano', label: `Ver o plano em ${props.session.title}` }
  return null
})
const target = computed<RouteLocationRaw>(() =>
  props.session.bot ? botRoute(props.session.bot.id, props.session.session_id) : { name: 'session', params: { id: props.session.session_id } },
)

watch(decision.error, (message) => { if (message) emit('error', message) })

defineExpose({ decide, canDecide })
</script>

<template>
  <div
    :id="`inbox-option-${session.session_id}`"
    role="option"
    :aria-selected="focused"
    :data-focused="focused ? 'true' : undefined"
    class="scroll-mb-12 group-focus-visible/list:data-[focused=true]:outline-2 group-focus-visible/list:data-[focused=true]:-outline-offset-2 group-focus-visible/list:data-[focused=true]:outline-primary"
  >
    <ConversationRow :session="session" variant="inbox" :focused="focused" @error="emit('error', $event)">
      <template v-if="decision.answered.value" #status>
        <span data-test="row-decided" class="shrink-0 text-xs text-fg-muted">{{ verdict === 'allow_once' ? 'Permitido uma vez' : verdict === 'deny' ? 'Negado' : 'Respondido' }}</span>
      </template>
      <template v-if="asksTool" #answer>
        <p
          v-if="decision.pending.value?.summary"
          data-test="row-pending-summary"
          :title="decision.pending.value.summary"
          class="m-0 mb-2.5 line-clamp-3 font-mono text-xs leading-relaxed break-all text-code-fg"
        >{{ decision.pending.value.summary }}</p>
        <div class="flex gap-2">
          <button
            type="button"
            data-test="inbox-allow"
            :disabled="decision.sending.value !== null"
            :class="[BTN, 'max-sm:grow']"
            :aria-label="`Permitir ${decision.pending.value?.tool_name} em ${session.title}`"
            @click="decide('allow_once')"
          >Permitir</button>
          <button
            type="button"
            data-test="inbox-deny"
            :disabled="decision.sending.value !== null"
            :class="[BTN_QUIET, 'max-sm:grow']"
            :aria-label="`Negar ${decision.pending.value?.tool_name} em ${session.title}`"
            @click="decide('deny')"
          >Negar</button>
        </div>
      </template>
      <template v-else-if="answerElsewhere && !decision.answered.value" #answer>
        <RouterLink data-test="inbox-open" :to="target" :class="[BTN, 'max-sm:w-full']" :aria-label="answerElsewhere.label">{{ answerElsewhere.text }}</RouterLink>
      </template>
    </ConversationRow>
  </div>
</template>
