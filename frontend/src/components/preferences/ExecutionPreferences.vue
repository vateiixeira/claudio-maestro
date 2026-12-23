<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useEventSocket } from '../../api/socket'
import { useUpdatesStore } from '../../stores/updates'
import { BTN } from '../ui/buttonStyles'
import IconCopy from '../icons/IconCopy.vue'
import PreferencePage from './PreferencePage.vue'
import PreferenceSection from './PreferenceSection.vue'
import { runModeLabel, runModeNotice, SERVICE_UNINSTALL, serviceInstallCommand } from '../../updates/runMode'

const updates = useUpdatesStore()
const socket = useEventSocket()
const runMode = computed(() => updates.state?.run_mode ?? null)
const isService = computed(() => runMode.value?.kind.startsWith('service-') ?? false)
const notice = computed(() => (runMode.value ? runModeNotice(runMode.value) : null))
const installCommand = computed(() => serviceInstallCommand(updates.state?.port))
const connectionText = computed(() => {
  switch (socket.status.value) {
    case 'connected': return 'Conectado'
    case 'reconnecting': return 'Sem conexão com o servidor. Reconectando…'
    default: return 'Conectando…'
  }
})
// runModeLabel joins "label: unit" for a custom service; split them using the unit the backend reports.
const modeParts = computed(() => {
  const info = runMode.value
  if (!info) return { label: '', unit: null as string | null }
  const label = runModeLabel(info)
  const suffix = info.unit ? `: ${info.unit}` : null
  if (suffix && label.endsWith(suffix)) return { label: label.slice(0, -suffix.length), unit: info.unit }
  return { label, unit: null }
})
const dotClass = computed(() => {
  switch (socket.status.value) {
    case 'connected': return 'bg-ok'
    case 'reconnecting': return 'bg-warning-soft'
    default: return 'bg-fg-subtle'
  }
})
const loadFailed = ref(false)
const copied = ref(false)
let copiedTimer: ReturnType<typeof setTimeout> | undefined
onBeforeUnmount(() => clearTimeout(copiedTimer))

async function load(): Promise<void> {
  loadFailed.value = false
  try {
    await updates.load()
  } catch {
    loadFailed.value = true
  }
}

async function copy(): Promise<void> {
  try {
    await navigator.clipboard.writeText(installCommand.value)
    copied.value = true
    clearTimeout(copiedTimer)
    copiedTimer = setTimeout(() => (copied.value = false), 1500)
  } catch {
    // No clipboard permission: the command stays visible to copy by hand.
  }
}

// The page may open straight on Preferências, before anything loaded the updates.
onMounted(load)

const line = 'grid items-center gap-x-6 gap-y-0.5 border-b border-line py-3 text-sm sm:grid-cols-[15rem_minmax(0,1fr)]'
</script>

<template>
  <PreferencePage
    title="Execução"
    lead="Como o Maestro está rodando nesta máquina e se esta tela está conectada a ele."
    :load-error="!runMode && loadFailed ? 'Não foi possível ler como o Maestro está rodando.' : null"
    retry-test="execution-retry"
    @retry="load"
  >
    <template v-if="runMode">
      <dl class="m-0 border-t border-line-strong">
        <div :class="line">
          <dt class="text-fg-muted">Como o Maestro está rodando</dt>
          <dd data-test="execution-mode" class="m-0 flex min-w-0 flex-wrap items-center gap-x-2 text-fg">
            <span>{{ modeParts.label }}</span>
            <span v-if="modeParts.unit" data-test="execution-unit" class="font-mono text-xs break-all text-fg-muted">{{ modeParts.unit }}</span>
          </dd>
        </div>
        <div :class="line">
          <dt class="text-fg-muted">Conexão com o servidor</dt>
          <dd data-test="execution-connection" class="m-0 flex min-w-0 items-center gap-2 text-fg">
            <span :class="['size-2 shrink-0 rounded-full', dotClass]" aria-hidden="true" />
            <span role="status">{{ connectionText }}</span>
          </dd>
        </div>
        <div :class="line">
          <dt class="text-fg-muted">Versão</dt>
          <dd data-test="execution-version" class="m-0 min-w-0 text-fg tabular-nums">{{ updates.state ? `v${updates.state.current}` : '' }}</dd>
        </div>
      </dl>
      <PreferenceSection v-if="notice" :title="runMode.unit ? 'Trocar pelo serviço oficial' : 'Deixar o Maestro sempre ligado'" data-test="run-mode-notice">
        <p class="m-0 max-w-[68ch] pt-3 text-sm leading-relaxed text-fg-muted">{{ notice }}</p>
        <div class="mt-3 flex max-w-2xl flex-wrap items-center gap-2 rounded-lg border border-line bg-bg p-1.5 pl-3">
          <code data-test="run-mode-command" class="scroll-thin min-w-0 flex-1 basis-64 overflow-x-auto py-1 font-mono text-xs whitespace-nowrap text-fg">{{ installCommand }}</code>
          <button type="button" data-test="execution-copy" :class="BTN" @click="copy"><IconCopy :size="14" />{{ copied ? 'Copiado' : 'Copiar' }}</button>
        </div>
      </PreferenceSection>
      <PreferenceSection v-if="isService" title="Remover o serviço" hint="Rode este comando na pasta do Maestro. Ele deixa de iniciar com a máquina; suas conversas continuam.">
        <code data-test="execution-uninstall" class="scroll-thin mt-3 block w-fit max-w-full overflow-x-auto rounded-lg border border-line bg-bg px-3 py-2 font-mono text-xs whitespace-nowrap text-fg">{{ SERVICE_UNINSTALL }}</code>
      </PreferenceSection>
    </template>
    <p v-else-if="!loadFailed" class="m-0 text-sm text-fg-muted" role="status">Carregando…</p>
  </PreferencePage>
</template>
