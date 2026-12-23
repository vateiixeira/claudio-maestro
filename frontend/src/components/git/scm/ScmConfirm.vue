<script setup lang="ts">
import IconPendulum from '../../icons/IconPendulum.vue'
import ConfirmDialog from '../../ConfirmDialog.vue'
import type { Confirmation } from '../../../git/confirmation'

defineProps<{ confirmation: Confirmation }>()
const emit = defineEmits<{ confirm: []; cancel: [] }>()
const folder = (path: string) => (path.includes('/') ? path.slice(0, path.lastIndexOf('/')) : '')
const base = (path: string) => path.slice(path.lastIndexOf('/') + 1)
</script>

<template>
  <ConfirmDialog :title="confirmation.title" :confirm-label="confirmation.confirmLabel" :tone="confirmation.tone" @confirm="emit('confirm')" @cancel="emit('cancel')">
    <div v-if="confirmation.running" data-test="confirm-running" class="flex items-start gap-2.5 border-y border-line py-2.5 text-[0.8125rem] leading-normal">
      <IconPendulum class="mt-0.5 text-ok" />
      <span><span class="font-medium">{{ confirmation.running.title }}</span> <span class="text-fg-muted">está em execução em {{ confirmation.repoName }}.</span></span>
    </div>
    <div v-if="confirmation.file" class="flex items-center gap-2.5 border-y border-line py-2.5">
      <span class="text-xs font-semibold text-fg-muted">{{ confirmation.file.kind }}</span>
      <span class="min-w-0 truncate"><span class="text-[0.8125rem]">{{ base(confirmation.file.path) }}</span><span class="ml-2 font-mono text-xs text-fg-subtle">{{ folder(confirmation.file.path) }}</span></span>
      <span class="ml-auto shrink-0 text-xs tabular-nums"><span v-if="confirmation.file.added != null" class="text-diff-add-fg">+{{ confirmation.file.added }}</span> <span v-if="confirmation.file.removed != null" class="text-diff-del-fg">−{{ confirmation.file.removed }}</span></span>
    </div>
    <p v-for="(line, index) in confirmation.lines" :key="index" class="m-0 text-sm leading-relaxed text-fg-muted" :class="{ 'text-xs text-fg-subtle': line.startsWith('Num arquivo novo') }">{{ line }}</p>
  </ConfirmDialog>
</template>
