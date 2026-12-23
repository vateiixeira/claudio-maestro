<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { errorMessage } from '../../api/http'
import { removeGroupText } from '../../groupList'
import type { Session, SessionGroup } from '../../types/api'
import { BTN, BTN_DANGER } from '../ui/buttonStyles'
import { removeGroup } from './removeGroup'

// Confirmation to remove a group. `sessions` are its conversations, from any project: they are released, never deleted.
// The parent decides where focus goes after `cancel` (back to the button that opened this).
const props = defineProps<{ group: SessionGroup; sessions: Session[] }>()
const emit = defineEmits<{ cancel: []; removed: []; error: [message: string] }>()

const removing = ref(false)
const cancelButton = ref<HTMLButtonElement | null>(null)
onMounted(() => cancelButton.value?.focus())

async function remove() {
  removing.value = true
  try {
    await removeGroup(props.group)
    emit('removed')
  } catch (e) {
    emit('error', errorMessage(e))
    emit('cancel')
  } finally {
    removing.value = false
  }
}
</script>

<template>
  <div
    data-test="group-confirm-remove"
    role="alertdialog"
    :aria-label="`Remover o agrupador ${group.name}?`"
    class="flex flex-col gap-2 rounded-lg border border-diff-del-fg/50 bg-panel p-3"
    @keydown.esc.prevent="emit('cancel')"
  >
    <p class="m-0 text-sm font-semibold [overflow-wrap:anywhere]">Remover o agrupador {{ group.name }}?</p>
    <p class="m-0 text-[0.8125rem] text-fg-muted">{{ removeGroupText(sessions) }}</p>
    <div class="flex flex-wrap gap-2">
      <button type="button" data-test="group-confirm-ok" :disabled="removing" :class="BTN_DANGER" @click="remove">{{ removing ? 'Removendo…' : 'Remover agrupador' }}</button>
      <button ref="cancelButton" type="button" data-test="group-confirm-cancel" :class="BTN" @click="emit('cancel')">Cancelar</button>
    </div>
  </div>
</template>
