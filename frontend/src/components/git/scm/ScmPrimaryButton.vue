<script setup lang="ts">
import { computed } from 'vue'
import IconPendulum from '../../icons/IconPendulum.vue'
import type { PrimaryAction } from '../../../git/primaryAction'

const props = defineProps<{ action: PrimaryAction; busy: string | null; available: boolean }>()
const emit = defineEmits<{ run: [] }>()
/** Ivory when it can act; while busy it stays so (the pendulum says why it is waiting). */
const off = computed(() => !props.busy && (props.action.disabled || !props.available))
</script>

<template>
  <button
    type="button"
    data-test="primary-action"
    :disabled="!!busy || action.disabled || !available"
    :aria-busy="busy ? 'true' : 'false'"
    :title="busy ? undefined : (action.reason ?? undefined)"
    :class="off ? 'bg-elevated text-fg-muted' : 'bg-primary text-primary-fg hover:bg-primary-soft'"
    class="inline-flex min-h-9 min-w-0 cursor-pointer items-center justify-center gap-1.5 rounded-lg px-3.5 py-1 text-sm font-semibold pointer-coarse:min-h-11 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default"
    @click="emit('run')"
  >
    <IconPendulum v-if="busy" />
    <span>{{ busy ?? action.label }}</span>
  </button>
</template>
