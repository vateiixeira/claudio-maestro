<script setup lang="ts">
import IconFermata from '../icons/IconFermata.vue'
import { computed, reactive, ref } from 'vue'
import { ApiError, answerPrompt, errorMessage } from '../../api/http'
import type { PermissionPrompt, PromptDecision } from '../../types/conversation'

const props = defineProps<{ sessionId: string; prompt: PermissionPrompt; live?: boolean }>()
const emit = defineEmits<{ resolved: [] }>()

const questions = computed(() => props.prompt.questions ?? [])
// Per question: the chosen labels and the free text.
const chosen = reactive<string[][]>(questions.value.map(() => []))
const other = reactive<string[]>(questions.value.map(() => ''))

const sending = ref<PromptDecision | null>(null)
const error = ref<string | null>(null)

function answerOf(index: number): string | string[] | null {
  const text = (other[index] ?? '').trim()
  if (text) return questions.value[index]?.multiSelect ? [text] : text
  const labels = chosen[index] ?? []
  if (!labels.length) return null
  return questions.value[index]?.multiSelect ? [...labels] : labels[0]!
}

const complete = computed(() => questions.value.length > 0 && questions.value.every((_, i) => answerOf(i) !== null))

function pick(index: number, label: string, multi: boolean, checked: boolean) {
  const current = chosen[index] ?? []
  if (!multi) chosen[index] = checked ? [label] : []
  else chosen[index] = checked ? [...current.filter((l) => l !== label), label] : current.filter((l) => l !== label)
}

async function send(decision: 'answer' | 'deny') {
  if (sending.value || (decision === 'answer' && !complete.value)) return
  sending.value = decision
  error.value = null
  try {
    if (decision === 'answer') {
      const answers: Record<string, string | string[]> = {}
      questions.value.forEach((q, i) => (answers[q.question] = answerOf(i)!))
      await answerPrompt(props.sessionId, props.prompt.prompt_id, 'answer', { answers })
    } else {
      await answerPrompt(props.sessionId, props.prompt.prompt_id, 'deny')
    }
    emit('resolved')
  } catch (e) {
    if (e instanceof ApiError && e.status === 409) emit('resolved')
    else error.value = errorMessage(e)
  } finally {
    sending.value = null
  }
}
</script>

<template>
  <div data-test="question-card" class="flex flex-col gap-3 rounded-xl border border-secondary/60 bg-panel p-4" :class="{ 'animate-decision': live }">
    <div class="flex items-center gap-2">
      <IconFermata :size="18" class="shrink-0 text-secondary" />
      <span class="font-semibold text-secondary-soft">Pergunta para você</span>
    </div>
    <fieldset
      v-for="(q, qi) in questions"
      :key="qi"
      class="m-0 flex min-w-0 flex-col gap-2 border-0 border-t border-line p-0 pt-3"
    >
      <legend class="float-left mb-1 w-full p-0 text-[0.9375rem] leading-snug font-medium text-fg">
        <span v-if="q.header" class="mr-2 rounded-md bg-elevated px-1.5 py-0.5 text-xs font-normal text-fg-muted">{{ q.header }}</span>
        {{ q.question }}
      </legend>
      <label
        v-for="opt in q.options"
        :key="opt.label"
        class="flex min-h-11 cursor-pointer items-start gap-2.5 rounded-lg border border-line-strong px-3 py-2 hover:bg-card has-[:checked]:border-primary has-[:checked]:bg-card"
      >
        <input
          :type="q.multiSelect ? 'checkbox' : 'radio'"
          :name="`${prompt.prompt_id}-${qi}`"
          :value="opt.label"
          :checked="chosen[qi]?.includes(opt.label)"
          class="mt-1 accent-primary"
          :disabled="sending !== null"
          @change="pick(qi, opt.label, !!q.multiSelect, ($event.target as HTMLInputElement).checked)"
        />
        <span class="flex flex-col">
          <span class="text-sm text-fg">{{ opt.label }}</span>
          <span v-if="opt.description" class="text-[0.8125rem] text-fg-muted">{{ opt.description }}</span>
        </span>
      </label>
      <label class="flex flex-col gap-1.5 text-sm font-medium text-fg">
        Outra resposta
        <input
          v-model="other[qi]"
          type="text"
          data-test="other-answer"
          class="field h-10 text-sm font-normal"
          :disabled="sending !== null"
          @keydown.enter.prevent="send('answer')"
        />
        <span v-if="q.multiSelect" data-test="other-hint" class="text-[0.8125rem] font-normal text-fg-muted">Se preenchida, substitui as opções marcadas.</span>
      </label>
    </fieldset>
    <p v-if="error" role="alert" class="m-0 text-sm text-diff-del-fg">{{ error }}</p>
    <div class="flex gap-2">
      <button
        type="button"
        data-test="answer"
        class="h-11 grow cursor-pointer rounded-lg border-none bg-primary text-sm font-semibold text-primary-fg hover:bg-primary-soft disabled:cursor-default disabled:opacity-60"
        :disabled="sending !== null || !complete"
        @click="send('answer')"
      >
        Responder
      </button>
      <button
        type="button"
        data-test="deny"
        class="h-11 grow cursor-pointer rounded-lg border border-line-strong bg-transparent text-sm font-medium text-fg hover:bg-card disabled:cursor-default disabled:opacity-60"
        :disabled="sending !== null"
        @click="send('deny')"
      >
        Recusar
      </button>
    </div>
  </div>
</template>
