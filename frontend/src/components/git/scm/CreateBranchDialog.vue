<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import ConfirmDialog from '../../ConfirmDialog.vue'
import TextField from '../../ui/TextField.vue'
import { branchNameProblem } from '../../../git/branchName'

const props = defineProps<{ from: string; sha: string | null; changes: number; initial: string; error: string | null; busy: boolean }>()
const emit = defineEmits<{ submit: [name: string]; cancel: [] }>()

const name = ref(props.initial)
const input = ref<InstanceType<typeof TextField> | null>(null)
const problem = computed(() => branchNameProblem(name.value))
// The server's refusal is about the name that was sent: typing another one takes it away.
const serverError = ref(props.error)
watch(() => props.error, (now) => { serverError.value = now })
watch(name, () => { serverError.value = null })
const shown = computed(() => problem.value ?? serverError.value)
const disabled = computed(() => props.busy || !name.value.trim() || problem.value != null)
const carried = computed(() => {
  if (props.changes === 0) return ''
  return props.changes === 1 ? ' A alteração não commitada vai junto.' : ` As ${props.changes} alterações não commitadas vão junto.`
})

onMounted(async () => {
  await nextTick()
  input.value?.focus()
})

function submit(): void {
  if (!disabled.value) emit('submit', name.value.trim())
}
</script>

<template>
  <ConfirmDialog title="Criar branch" confirm-label="Criar branch" :confirm-disabled="disabled" :autofocus="false" @confirm="submit" @cancel="emit('cancel')">
    <TextField ref="input" v-model="name" mono test="branch-name" label="Nome da branch" placeholder="feat/nome-da-branch" @enter="submit">
      <template #hint>Sai de <span class="font-mono text-xs">{{ from }}</span><template v-if="sha"> (<span class="font-mono text-xs">{{ sha }}</span>)</template> e troca para ela.{{ carried }}</template>
      <p v-if="shown" data-test="branch-error" role="alert" class="m-0 text-[0.8125rem] text-diff-del-fg">{{ shown }}</p>
    </TextField>
  </ConfirmDialog>
</template>
