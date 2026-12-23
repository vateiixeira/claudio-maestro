<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { BTN } from '../ui/buttonStyles'
import type { RunModeInfo } from '../../types/api'
import { runModeNotice, serviceInstallCommand } from '../../updates/runMode'

const props = defineProps<{ runMode: RunModeInfo; port?: number }>()
const text = computed(() => runModeNotice(props.runMode))
const command = computed(() => serviceInstallCommand(props.port))
const copied = ref(false)
let timer: ReturnType<typeof setTimeout> | undefined
onBeforeUnmount(() => clearTimeout(timer))

async function copy(): Promise<void> {
  try {
    await navigator.clipboard.writeText(command.value)
    copied.value = true
    clearTimeout(timer)
    timer = setTimeout(() => (copied.value = false), 1500)
  } catch {
    // No clipboard permission: the command stays visible to copy by hand.
  }
}
</script>

<template>
  <div v-if="text" data-test="run-mode-notice" class="flex flex-col gap-2 rounded-lg border border-line bg-elevated px-3.5 py-3 text-[0.8125rem] leading-[1.5] text-fg-muted">
    <p class="m-0">{{ text }}</p>
    <div class="flex flex-wrap items-center gap-2">
      <code data-test="run-mode-command" class="scroll-thin min-w-0 flex-1 basis-56 overflow-x-auto font-mono text-xs whitespace-nowrap text-fg">{{ command }}</code>
      <button type="button" data-test="run-mode-copy" :class="BTN" @click="copy">
        {{ copied ? 'Copiado' : 'Copiar' }}
      </button>
    </div>
  </div>
</template>
