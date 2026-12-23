<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted } from 'vue'
import IconAlert from '../icons/IconAlert.vue'
import { useUpdatesStore } from '../../stores/updates'
import { BTN, BTN_QUIET } from '../ui/buttonStyles'

const POLL_MS = 15_000

const updates = useUpdatesStore()
const open = computed(() => updates.agentdOpenSessions)
const busyText = computed(() =>
  open.value === 1
    ? '1 conversa ainda está aberta; ela fecha sozinha quando ficar parada.'
    : `${open.value} conversas ainda estão abertas; elas fecham sozinhas quando ficam paradas.`,
)

let timer: ReturnType<typeof setInterval> | undefined
onMounted(() => {
  timer = setInterval(() => {
    if (updates.showAgentdNotice) updates.load().catch(() => {})
  }, POLL_MS)
})
onBeforeUnmount(() => clearInterval(timer))
</script>

<template>
  <div
    v-if="updates.showAgentdNotice"
    data-test="agentd-notice"
    role="status"
    class="mx-2.5 mb-2 flex shrink-0 flex-col gap-2 rounded-lg border border-line bg-elevated px-3 py-2.5 text-[0.8125rem] leading-[1.5] text-fg-muted"
  >
    <p class="m-0 flex items-start gap-1.5">
      <IconAlert :size="13" class="mt-[3px] text-warning-soft" />
      <span>
        A atualização mudou a parte que mantém as conversas abertas. Reinicie-a para usar a versão nova.
        <template v-if="updates.agentdBusy">{{ busyText }}</template>
      </span>
    </p>
    <div class="flex flex-wrap items-center gap-1.5">
      <button type="button" data-test="agentd-restart" :class="BTN" :disabled="updates.agentdBusy || updates.agentdRestarting" @click="updates.restartAgentd()">{{ updates.agentdRestarting ? 'Reiniciando…' : 'Reiniciar agora' }}</button>
      <button type="button" data-test="agentd-dismiss" :class="BTN_QUIET" @click="updates.dismissAgentdNotice()">Dispensar</button>
    </div>
    <p v-if="updates.agentdError" data-test="agentd-error" role="alert" class="m-0 text-diff-del-fg">{{ updates.agentdError }}</p>
  </div>
</template>
