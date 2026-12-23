<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { errorMessage, getAppState, listProviders, putAppState } from '../../api/http'
import { ALL_EFFORTS, ALL_MODES, CODEX_EFFORTS, EFFORT_LABELS, KIMI_EFFORTS, MODE_LABELS } from '../../sessionOptions'
import { useModelsStore } from '../../stores/models'
import { useLayoutStore } from '../../stores/layout'
import type { Effort, PermissionMode } from '../../types/api'
import BypassConfirmDialog from '../session/BypassConfirmDialog.vue'
import OptionMenu, { type MenuOption } from '../session/OptionMenu.vue'
import ClaudeProfilePreferences from './ClaudeProfilePreferences.vue'
import CodexPreferences from './CodexPreferences.vue'
import PreferencePage from './PreferencePage.vue'
import PreferenceRow from './PreferenceRow.vue'
import PreferenceSaveBar from './PreferenceSaveBar.vue'
import PreferenceSection from './PreferenceSection.vue'
import { useFormDraft } from './useFormDraft'
import KindMark from '../ui/KindMark.vue'
import { AGENTS } from '../../identity'

// Menu value of "Padrão"; it must not collide with a real option (the "default" mode, the SDK's "default" model).
const INHERIT = 'inherit-default'

const models = useModelsStore()
const layout = useLayoutStore()
void models.ensure()

const loading = ref(true)
const loadError = ref<string | null>(null)
// Defaults for new conversations; `null` is "Padrão" (the CLI decides).
const newModel = ref<string | null>(null)
const newEffort = ref<Effort | null>(null)
const newMode = ref<PermissionMode | null>(null)
// Kimi Code as a provider of new conversations; `kimiInstalled` is null while unknown.
const kimiEnabled = ref(false)
const kimiInstalled = ref<boolean | null>(null)
// Defaults for new Kimi conversations; `null` is "Padrão" (the Kimi CLI decides).
const kimiNewModel = ref<string | null>(null)
const kimiNewEffort = ref<Effort | null>(null)
const codexEnabled = ref(false)
const codexInstalled = ref<boolean | null>(null)
const codexNewModel = ref<string | null>(null)
const codexNewEffort = ref<Effort | null>(null)
const codexNewMode = ref<PermissionMode | null>(null)
watch(kimiEnabled, (enabled) => { if (enabled) void models.ensureKimi() })
// "Sem perguntas" runs every tool without asking, so choosing it opens a confirmation first.
const confirmingBypass = ref(false)
function selectMode(value: string) {
  if (value === 'bypassPermissions') {
    confirmingBypass.value = true
    return
  }
  newMode.value = value === INHERIT ? null : (value as PermissionMode)
}
function confirmBypass() {
  confirmingBypass.value = false
  newMode.value = 'bypassPermissions'
}
const saving = ref(false)
const saved = ref(false)
const error = ref<string | null>(null)
const { dirty, settle, discard } = useFormDraft({
  newModel, newEffort, newMode, kimiEnabled, kimiNewModel, kimiNewEffort, codexEnabled, codexNewModel, codexNewEffort, codexNewMode,
})
function drop() {
  error.value = null
  discard()
}

const modelOptions = computed<MenuOption[]>(() => [
  { value: INHERIT, label: 'Padrão' },
  ...models.models.map((m) => ({ value: m.value, label: m.displayName, description: m.description })),
])
const modelText = computed(() => models.models.find((m) => m.value === newModel.value)?.displayName ?? newModel.value ?? 'Padrão')
const effortOptions: MenuOption[] = [
  { value: INHERIT, label: 'Padrão' },
  ...ALL_EFFORTS.map((e) => ({ value: e, label: EFFORT_LABELS[e] })),
]
const modeOptions: MenuOption[] = [
  { value: INHERIT, label: 'Padrão da conta' },
  ...ALL_MODES.map((m) => ({ value: m, label: MODE_LABELS[m] })),
]
const kimiModelOptions = computed<MenuOption[]>(() => [
  { value: INHERIT, label: 'Padrão' },
  ...models.kimiModels.map((m) => ({ value: m.value, label: m.displayName, description: m.description })),
])
const kimiModelText = computed(() => models.kimiModels.find((m) => m.value === kimiNewModel.value)?.displayName ?? kimiNewModel.value ?? 'Padrão')
const kimiEffortOptions: MenuOption[] = [
  { value: INHERIT, label: 'Padrão' },
  ...KIMI_EFFORTS.map((e) => ({ value: e, label: EFFORT_LABELS[e] })),
]

const ready = computed(() => !loading.value && loadError.value === null)

function preferencesOf(state: unknown): Record<string, unknown> {
  const value = (state as Record<string, unknown> | null | undefined)?.preferences
  return value && typeof value === 'object' && !Array.isArray(value) ? { ...(value as Record<string, unknown>) } : {}
}

async function load(): Promise<void> {
  loading.value = true
  loadError.value = null
  try {
    const prefs = preferencesOf(await getAppState())
    newModel.value = typeof prefs.new_session_model === 'string' && prefs.new_session_model.trim() !== '' ? prefs.new_session_model : null
    newEffort.value = ALL_EFFORTS.find((e) => e === prefs.new_session_effort) ?? null
    newMode.value = ALL_MODES.find((m) => m === prefs.new_session_mode) ?? null
    kimiEnabled.value = prefs.kimi_enabled === true
    kimiNewModel.value = typeof prefs.kimi_new_session_model === 'string' && prefs.kimi_new_session_model.trim() !== '' ? prefs.kimi_new_session_model : null
    kimiNewEffort.value = KIMI_EFFORTS.find((e) => e === prefs.kimi_new_session_effort) ?? null
    codexEnabled.value = prefs.codex_enabled === true
    codexNewModel.value = typeof prefs.codex_new_session_model === 'string' && prefs.codex_new_session_model.trim() !== '' ? prefs.codex_new_session_model : null
    codexNewEffort.value = CODEX_EFFORTS.find((e) => e === prefs.codex_new_session_effort) ?? null
    codexNewMode.value = ALL_MODES.find((m) => m === prefs.codex_new_session_mode) ?? null
    settle()
    saved.value = false
    error.value = null
  } catch (e) {
    loadError.value = errorMessage(e)
  } finally {
    loading.value = false
  }
  listProviders()
    .then((list) => {
      const entries = Array.isArray(list) ? list : []
      kimiInstalled.value = entries.find((p) => p.id === 'kimi')?.available ?? null
      codexInstalled.value = entries.find((p) => p.id === 'codex')?.available ?? null
    })
    .catch(() => {}) // without the status the help text just does not say it
}

// Any edit takes the confirmation away.
watch(
  [newModel, newEffort, newMode, kimiEnabled, kimiNewModel, kimiNewEffort, codexEnabled, codexNewModel, codexNewEffort, codexNewMode],
  () => { saved.value = false },
)

async function save(): Promise<void> {
  if (!ready.value || saving.value) return
  error.value = null
  saved.value = false
  saving.value = true
  try {
    // The whole object is saved: read it again so keys changed elsewhere are kept.
    const prefs = preferencesOf(await getAppState())
    prefs.new_session_model = newModel.value
    prefs.new_session_effort = newEffort.value
    prefs.new_session_mode = newMode.value
    prefs.kimi_enabled = kimiEnabled.value
    prefs.kimi_new_session_model = kimiNewModel.value
    prefs.kimi_new_session_effort = kimiNewEffort.value
    prefs.codex_enabled = codexEnabled.value
    prefs.codex_new_session_model = codexNewModel.value
    prefs.codex_new_session_effort = codexNewEffort.value
    prefs.codex_new_session_mode = codexNewMode.value
    await putAppState('preferences', prefs)
    layout.codexEnabled = prefs.codex_enabled === true
    settle()
    await nextTick() // let the edit watcher run before confirming
    saved.value = true
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>

<template>
  <form aria-label="Preferências de conversas" :aria-busy="loading" @submit.prevent="save">
    <PreferencePage
      title="Conversas"
      lead="Com quais agentes você conversa e como cada conversa nova começa. Na própria conversa dá para mudar tudo."
      :load-error="loadError && `Não foi possível ler as preferências. ${loadError}`"
      retry-test="retry"
      @retry="load"
    >
      <PreferenceSection title="Claude" hint-id="pref-new-help">
        <template #icon><KindMark :identity="AGENTS.claude" /></template>
        <template #hint>
          “Padrão” segue o modelo e o raciocínio do Claude e a permissão do seu
          <code class="font-mono text-xs text-fg">settings.json</code>. “Sem perguntas” pede confirmação ao escolher.
        </template>
        <PreferenceRow label="Modelo" hint="Quem responde nas conversas novas.">
          <OptionMenu
            data-test="pref-new-model"
            name="Modelo padrão"
            :text="modelText"
            :options="modelOptions"
            :selected="newModel ?? INHERIT"
            :disabled="!ready"
            @select="(v) => (newModel = v === INHERIT ? null : v)"
          />
        </PreferenceRow>
        <PreferenceRow label="Raciocínio" hint="Quanto o Claude pensa antes de agir. Mais alto demora e gasta mais.">
          <OptionMenu
            data-test="pref-new-effort"
            name="Raciocínio padrão"
            :text="`Raciocínio ${newEffort ? EFFORT_LABELS[newEffort] : 'padrão'}`"
            :options="effortOptions"
            :selected="newEffort ?? INHERIT"
            :disabled="!ready"
            @select="(v) => (newEffort = v === INHERIT ? null : (v as Effort))"
          />
        </PreferenceRow>
        <PreferenceRow label="Permissões" hint="O que ele pode fazer sem perguntar a você.">
          <OptionMenu
            data-test="pref-new-mode"
            name="Modo padrão"
            :text="newMode ? MODE_LABELS[newMode] : 'Modo padrão'"
            :options="modeOptions"
            :selected="newMode ?? INHERIT"
            :highlight="newMode === 'bypassPermissions'"
            :disabled="!ready"
            @select="selectMode"
          />
        </PreferenceRow>
        <ClaudeProfilePreferences />
      </PreferenceSection>

      <PreferenceSection title="Kimi">
        <template #icon><KindMark :identity="AGENTS.kimi" /></template>
        <PreferenceRow label="Oferecer o Kimi nas conversas novas" control-id="pref-kimi" hint-id="pref-kimi-help">
          <template #hint>
            Precisa do comando <code class="font-mono text-xs text-fg">kimi</code> instalado e com a conta conectada nesta máquina.
            <template v-if="kimiInstalled === true">Ele foi encontrado.</template>
            <template v-else-if="kimiInstalled === false">Ele não foi encontrado nesta máquina.</template>
          </template>
          <input
            id="pref-kimi"
            v-model="kimiEnabled"
            type="checkbox"
            data-test="pref-kimi"
            aria-describedby="pref-kimi-help"
            class="size-5 cursor-pointer accent-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default"
            :disabled="!ready"
          />
        </PreferenceRow>
        <template v-if="kimiEnabled">
          <PreferenceRow label="Modelo" hint="“Padrão” deixa a escolha com o Kimi.">
            <OptionMenu
              data-test="pref-kimi-model"
              name="Modelo padrão do Kimi"
              :text="kimiModelText"
              :options="kimiModelOptions"
              :selected="kimiNewModel ?? INHERIT"
              :disabled="!ready"
              @select="(v) => (kimiNewModel = v === INHERIT ? null : v)"
            />
          </PreferenceRow>
          <PreferenceRow label="Raciocínio">
            <OptionMenu
              data-test="pref-kimi-effort"
              name="Raciocínio padrão do Kimi"
              :text="`Raciocínio ${kimiNewEffort ? EFFORT_LABELS[kimiNewEffort] : 'padrão'}`"
              :options="kimiEffortOptions"
              :selected="kimiNewEffort ?? INHERIT"
              :disabled="!ready"
              @select="(v) => (kimiNewEffort = v === INHERIT ? null : (v as Effort))"
            />
          </PreferenceRow>
        </template>
      </PreferenceSection>

      <CodexPreferences
        v-model:enabled="codexEnabled"
        v-model:model="codexNewModel"
        v-model:effort="codexNewEffort"
        v-model:mode="codexNewMode"
        :disabled="!ready"
        :installed="codexInstalled"
      />
    </PreferencePage>

    <PreferenceSaveBar :dirty="dirty" :saving="saving" :saved="saved" :error="error" @save="save" @discard="drop" />

    <BypassConfirmDialog v-if="confirmingBypass" @cancel="confirmingBypass = false" @confirm="confirmBypass" />
  </form>
</template>
