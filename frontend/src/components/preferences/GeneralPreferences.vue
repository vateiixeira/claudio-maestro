<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { errorMessage, getAppState, putAppState } from '../../api/http'
import { editorCommandProblem, formatEditorCommand, parseEditorCommand } from '../../preferences'
import { DEFAULT_FINISHED_AFTER_DAYS, useLayoutStore } from '../../stores/layout'
import { loadEverything } from '../../stores/realtime'
import { formatActivity } from '../../format'
import { useUpdatesStore } from '../../stores/updates'
import PreferencePage from './PreferencePage.vue'
import PreferenceRow from './PreferenceRow.vue'
import PreferenceSaveBar from './PreferenceSaveBar.vue'
import PreferenceSection from './PreferenceSection.vue'
import { useFormDraft } from './useFormDraft'

const MIN_DAYS = 1
const MAX_DAYS = 365
const DEFAULT_EDITOR = 'code'

const layout = useLayoutStore()

const updates = useUpdatesStore()
const versionStatus = computed(() => {
  const s = updates.state
  if (!s) return null
  if (!s.enabled) return 'verificação de versões desligada (MAESTRO_UPDATE_CHECK=0)'
  if (s.available && s.latest) return null // the button below says it
  return s.checked_at ? `verificado ${formatActivity(s.checked_at)}` : 'ainda não verificado'
})

const loading = ref(true)
const loadError = ref<string | null>(null)
const editorText = ref('')
const daysText = ref(String(layout.finishedAfterDays))
const saving = ref(false)
const saved = ref(false)
const error = ref<string | null>(null)
const { dirty, settle, discard } = useFormDraft({ editor: editorText, days: daysText })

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
    const command = prefs.editor_command
    editorText.value = Array.isArray(command) && command.every((p) => typeof p === 'string') ? formatEditorCommand(command) : ''
    const days = prefs.finished_after_days
    daysText.value = String(typeof days === 'number' && Number.isInteger(days) && days > 0 ? days : DEFAULT_FINISHED_AFTER_DAYS)
    settle()
    saved.value = false
    error.value = null
  } catch (e) {
    loadError.value = errorMessage(e)
  } finally {
    loading.value = false
  }
}

// Any edit takes the confirmation away.
watch([editorText, daysText], () => { saved.value = false })
function drop() {
  error.value = null
  discard()
}

async function save(): Promise<void> {
  if (!ready.value || saving.value) return
  error.value = null
  saved.value = false
  const raw = String(daysText.value).trim() // a number input gives a number
  const days = Number(raw)
  if (!/^\d+$/.test(raw) || days < MIN_DAYS || days > MAX_DAYS) {
    error.value = `Informe um número inteiro de dias entre ${MIN_DAYS} e ${MAX_DAYS}.`
    return
  }
  let command: string[]
  try {
    command = parseEditorCommand(editorText.value)
  } catch (e) {
    error.value = errorMessage(e)
    return
  }
  const problem = editorCommandProblem(command)
  if (problem) {
    error.value = problem
    return
  }
  saving.value = true
  try {
    // The whole object is saved: read it again so keys changed elsewhere are kept.
    const prefs = preferencesOf(await getAppState())
    const daysChanged = prefs.finished_after_days !== days
    prefs.finished_after_days = days
    if (command.length > 0) prefs.editor_command = command
    else delete prefs.editor_command
    await putAppState('preferences', prefs)
    layout.finishedAfterDays = days
    daysText.value = String(days)
    editorText.value = formatEditorCommand(command)
    settle()
    await nextTick() // let the edit watcher run before confirming
    saved.value = true
    // Hidden counts and finished sessions depend on the number of days.
    if (daysChanged) loadEverything().catch(() => {})
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>

<template>
  <form aria-label="Preferências gerais" :aria-busy="loading" @submit.prevent="save">
    <PreferencePage
      title="Geral"
      lead="Onde os arquivos abrem, quando uma conversa parada sai da lista e qual é a versão instalada."
      :load-error="loadError && `Não foi possível ler as preferências. ${loadError}`"
      retry-test="retry"
      @retry="load"
    >
      <PreferenceSection title="Editor">
        <PreferenceRow label="Comando do editor" control-id="pref-editor" stack>
          <template #hint>
            <span id="pref-editor-help" data-test="editor-help">
              É o que “Abrir no editor” roda. O caminho do arquivo ou da pasta entra sozinho no final, como em
              <code class="font-mono text-xs text-fg">code --reuse-window /caminho</code>; não escreva o caminho aqui.
              Use aspas nas partes com espaço. Vazio, o app usa <code class="font-mono text-xs text-fg">{{ DEFAULT_EDITOR }}</code>.
            </span>
          </template>
          <input
            id="pref-editor"
            v-model="editorText"
            type="text"
            autocomplete="off"
            spellcheck="false"
            :placeholder="DEFAULT_EDITOR"
            :disabled="!ready"
            aria-describedby="pref-editor-help"
            class="field h-10 max-w-xl font-mono text-[0.8125rem]"
          />
        </PreferenceRow>
      </PreferenceSection>

      <PreferenceSection title="Lista de conversas">
        <PreferenceRow label="Tirar da lista as conversas paradas" control-id="pref-days" hint-id="pref-days-help" :hint="`Depois desse tempo sem mensagem, a conversa sai do menu e fica em Finalizadas, na tela do projeto. Nada é apagado. De ${MIN_DAYS} a ${MAX_DAYS} dias.`">
          <span class="text-sm text-fg-muted">depois de</span>
          <input
            id="pref-days"
            v-model="daysText"
            type="number"
            inputmode="numeric"
            :min="MIN_DAYS"
            :max="MAX_DAYS"
            step="1"
            :disabled="!ready"
            aria-describedby="pref-days-help"
            class="field h-10 w-20! text-sm tabular-nums"
          />
          <span class="text-sm text-fg-muted">dias</span>
        </PreferenceRow>
      </PreferenceSection>

      <PreferenceSection v-if="updates.state" title="Versão">
        <PreferenceRow label="Instalada neste computador">
          <p data-test="pref-version" class="m-0 text-sm text-fg-muted tabular-nums"><span class="text-fg">{{ updates.state.current }}</span>, <template v-if="versionStatus">{{ versionStatus }}</template><button
              v-else
              type="button"
              class="inline-flex cursor-pointer items-center border-0 bg-transparent p-0 text-sm text-info underline underline-offset-4 hover:text-fg pointer-coarse:min-h-11"
              @click="updates.openModal()"
            >{{ updates.state.latest?.version }} disponível</button></p>
        </PreferenceRow>
      </PreferenceSection>
    </PreferencePage>

    <PreferenceSaveBar :dirty="dirty" :saving="saving" :saved="saved" :error="error" @save="save" @discard="drop" />
  </form>
</template>
