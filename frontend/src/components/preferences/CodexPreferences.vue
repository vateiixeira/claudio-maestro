<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ALL_MODES, CODEX_MODE_DESCRIPTIONS, codexDefaultModel, codexEffortLevels, EFFORT_LABELS, MODE_LABELS } from '../../sessionOptions'
import { useCodexCliStore } from '../../stores/codexCli'
import { useModelsStore } from '../../stores/models'
import type { Effort, PermissionMode } from '../../types/api'
import BypassConfirmDialog from '../session/BypassConfirmDialog.vue'
import CodexCliFooter from '../session/CodexCliFooter.vue'
import OptionMenu, { type MenuOption } from '../session/OptionMenu.vue'
import KindMark from '../ui/KindMark.vue'
import { AGENTS } from '../../identity'
import PreferenceRow from './PreferenceRow.vue'
import PreferenceSection from './PreferenceSection.vue'

defineProps<{ disabled: boolean; installed: boolean | null }>()
const enabled = defineModel<boolean>('enabled', { required: true })
const model = defineModel<string | null>('model', { required: true })
const effort = defineModel<Effort | null>('effort', { required: true })
const mode = defineModel<PermissionMode | null>('mode', { required: true })
const INHERIT = 'inherit-default'
const modeOptions: MenuOption[] = [
  { value: INHERIT, label: 'Padrão do Maestro', description: CODEX_MODE_DESCRIPTIONS.default },
  ...ALL_MODES.map((value) => ({ value, label: MODE_LABELS[value], description: CODEX_MODE_DESCRIPTIONS[value] })),
]
const confirmingBypass = ref(false)

function selectMode(value: string) {
  if (value === 'bypassPermissions') {
    confirmingBypass.value = true
    return
  }
  mode.value = value === INHERIT ? null : value as PermissionMode
}

function confirmBypass() {
  confirmingBypass.value = false
  mode.value = 'bypassPermissions'
}

const cli = useCodexCliStore()
const models = useModelsStore()
watch(enabled, (value) => { if (value) void models.ensureFor('codex') }, { immediate: true })

const cliDefault = computed(() => codexDefaultModel(models.codexModels, cli.info?.default_model))
const currentModel = computed(() => model.value ? models.codexModels.find((entry) => entry.value === model.value) : cliDefault.value)
const defaultModelLabel = computed(() => {
  const label = cliDefault.value?.displayName ?? cli.info?.default_model
  return label ? `Padrão, ${label}` : 'Padrão'
})
const modelOptions = computed<MenuOption[]>(() => [
  { value: INHERIT, label: defaultModelLabel.value },
  ...models.codexModels.map((entry) => ({ value: entry.value, label: entry.displayName, description: entry.description })),
])
const effortLevels = computed(() => codexEffortLevels(currentModel.value))
const effortOptions = computed<MenuOption[]>(() => [
  { value: INHERIT, label: 'Padrão' },
  ...effortLevels.value.map((level) => ({ value: level, label: EFFORT_LABELS[level] })),
])
const defaultEffort = computed(() => model.value ? currentModel.value?.defaultEffort : (cli.info?.default_effort ?? currentModel.value?.defaultEffort))
const effortText = computed(() => {
  if (effort.value) return `Raciocínio ${EFFORT_LABELS[effort.value]}`
  return defaultEffort.value ? `Raciocínio padrão, ${EFFORT_LABELS[defaultEffort.value]}` : 'Raciocínio padrão'
})

function selectModel(value: string) {
  model.value = value === INHERIT ? null : value
  const selected = model.value ? models.codexModels.find((entry) => entry.value === model.value) : cliDefault.value
  if (effort.value && selected && !codexEffortLevels(selected).includes(effort.value)) effort.value = null
}
</script>

<template>
  <PreferenceSection title="Codex">
    <template #icon><KindMark :identity="AGENTS.codex" /></template>
    <PreferenceRow label="Oferecer o Codex nas conversas novas" control-id="pref-codex" hint-id="pref-codex-help">
      <template #hint>
        Precisa do comando <code class="font-mono text-xs text-fg">codex</code> instalado nesta máquina.
        <template v-if="installed === false && !cli.info?.installed">O comando ainda não foi encontrado.</template>
      </template>
      <input
        id="pref-codex"
        v-model="enabled"
        type="checkbox"
        data-test="pref-codex"
        aria-describedby="pref-codex-help"
        class="size-5 cursor-pointer accent-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default"
        :disabled="disabled"
      />
    </PreferenceRow>
    <template v-if="enabled">
      <PreferenceRow label="Modelo" hint="“Padrão” segue o que está configurado no Codex.">
        <OptionMenu
          data-test="pref-codex-model"
          name="Modelo padrão do Codex"
          :text="model ? (currentModel?.displayName ?? model) : defaultModelLabel"
          :options="modelOptions"
          :selected="model ?? INHERIT"
          :disabled="disabled"
          @select="selectModel"
        />
      </PreferenceRow>
      <PreferenceRow label="Raciocínio">
        <OptionMenu
          data-test="pref-codex-effort"
          name="Raciocínio padrão do Codex"
          :text="effortText"
          :options="effortOptions"
          :selected="effort ?? INHERIT"
          :disabled="disabled"
          @select="(value) => (effort = value === INHERIT ? null : (value as Effort))"
        />
      </PreferenceRow>
      <PreferenceRow label="Permissões" hint="O que ele pode fazer sem perguntar a você.">
        <OptionMenu
          data-test="pref-codex-mode"
          name="Modo padrão do Codex"
          :text="mode ? MODE_LABELS[mode] : 'Modo padrão'"
          :options="modeOptions"
          :selected="mode ?? INHERIT"
          :highlight="mode === 'bypassPermissions'"
          :disabled="disabled"
          @select="selectMode"
        />
      </PreferenceRow>
      <PreferenceRow label="Conta e consumo" stack><CodexCliFooter class="w-full max-w-sm" /></PreferenceRow>
      <BypassConfirmDialog
        v-if="confirmingBypass"
        provider-name="Codex"
        @cancel="confirmingBypass = false"
        @confirm="confirmBypass"
      />
    </template>
  </PreferenceSection>
</template>
