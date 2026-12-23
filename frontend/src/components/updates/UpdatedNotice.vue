<script setup lang="ts">
import IconCheck from '../icons/IconCheck.vue'
import IconClose from '../icons/IconClose.vue'
import { useUpdatesStore } from '../../stores/updates'

const updates = useUpdatesStore()
</script>

<template>
  <div
    v-if="updates.showUpdatedNotice && updates.state?.last_result"
    data-test="updated-notice"
    role="status"
    class="flex min-w-0 shrink-0 items-center gap-1.5 px-4 pb-1 text-[0.8125rem] text-fg-muted"
  >
    <IconCheck :size="12" class="shrink-0 text-ok" />
    <span class="min-w-0 truncate">
      Atualizado para {{ updates.state.last_result.to }}
      <span class="text-fg-subtle">(antes {{ updates.state.last_result.from }})</span>
    </span>
    <button
      type="button"
      data-test="updated-dismiss"
      aria-label="Dispensar o aviso"
      class="ml-auto flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-md border-none bg-transparent p-0 text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:size-11"
      @click="updates.dismissUpdatedNotice()"
    ><IconClose :size="12" /></button>
  </div>
</template>
