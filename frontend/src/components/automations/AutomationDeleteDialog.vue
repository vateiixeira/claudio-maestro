<script setup lang="ts">
import { ref } from 'vue'
import { fill } from '../../bots/texts'
import { DELETE, DELETE_BOT_BODY, DELETE_DONT_ASK, DELETE_PROJECT_BODY, DELETE_TITLE } from '../../automations/texts'
import ConfirmDialog from '../ConfirmDialog.vue'

// The question before deleting an automation. It does not delete: it says whether to (and whether to stop asking).
// `useAutomationDelete` drives it; the screen that asks draws it.
const props = defineProps<{ name: string; kind: 'bot' | 'project' }>()
const emit = defineEmits<{ confirm: [dontAsk: boolean]; cancel: [] }>()

const dontAsk = ref(false)
</script>

<template>
  <ConfirmDialog :title="fill(DELETE_TITLE, { name: props.name })" :confirm-label="DELETE" tone="danger" @confirm="emit('confirm', dontAsk)" @cancel="emit('cancel')">
    <p data-test="automation-delete-body" class="m-0 text-[0.9375rem] text-fg-muted">{{ props.kind === 'bot' ? DELETE_BOT_BODY : DELETE_PROJECT_BODY }}</p>
    <label class="flex cursor-pointer items-center gap-2 text-sm text-fg pointer-coarse:min-h-11">
      <input v-model="dontAsk" type="checkbox" data-test="dont-ask" class="size-4 accent-primary" />
      {{ DELETE_DONT_ASK }}
    </label>
  </ConfirmDialog>
</template>
