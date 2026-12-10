<script setup lang="ts">
import { fill } from '../../bots/texts'
import { DELETE_CONFIRM, DELETE_DESCRIPTION, DELETE_TITLE } from '../../bots/textsSidebar'
import type { Bot } from '../../types/api'
import ConfirmDialog from '../ConfirmDialog.vue'

// The confirmation of "Apagar bot", the same in the sidebar and in the settings: the folder stays, with the soul and the memory.
defineProps<{ bot: Pick<Bot, 'name' | 'home'> }>()
defineEmits<{ confirm: []; cancel: [] }>()
</script>

<template>
  <ConfirmDialog
    :title="fill(DELETE_TITLE, { name: bot.name })"
    :confirm-label="DELETE_CONFIRM"
    tone="danger"
    @confirm="$emit('confirm')"
    @cancel="$emit('cancel')"
  >
    <p class="m-0 text-sm text-fg-muted">{{ fill(DELETE_DESCRIPTION, { path: bot.home }) }}</p>
  </ConfirmDialog>
</template>
