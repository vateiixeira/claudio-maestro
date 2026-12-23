<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref, toRefs, watch } from 'vue'
import { errorMessage, getDigestConfig, listDigestRuns, putDigestConfig, runDigest } from '../../api/http'
import { MAX_INSTRUCTIONS, digestConfigProblem, digestStatusText, type DigestForm } from '../../digestConfig'
import { formatActivity } from '../../format'
import ToggleSwitch from '../ui/ToggleSwitch.vue'
import { ALL_EFFORTS, EFFORT_LABELS } from '../../sessionOptions'
import { useDigestStore } from '../../stores/digest'
import { useModelsStore } from '../../stores/models'
import type { DigestConfig, DigestRun } from '../../types/api'
import { BTN, ERROR } from '../ui/buttonStyles'
import IconChevron from '../icons/IconChevron.vue'
import ChoiceList from '../ui/ChoiceList.vue'
import PreferencePage from './PreferencePage.vue'
import PreferenceRow from './PreferenceRow.vue'
import PreferenceSaveBar from './PreferenceSaveBar.vue'
import PreferenceSection from './PreferenceSection.vue'
import TextField from '../ui/TextField.vue'
import { useFormDraft } from './useFormDraft'

const digest = useDigestStore()
const models = useModelsStore()

const TRIGGER_LABELS: Record<DigestRun['trigger'], string> = {
  auto: 'Automática',
  auto_closure: 'Verificação automática',
  manual_all: 'Rodar agora',
  manual_session: 'Resumir conversa',
}

const form = reactive<DigestForm>({
  enabled: false, model: 'sonnet', effort: 'medium', extra_instructions: '',
  interval_minutes: '10', min_new_messages: '10', open_turn_minutes: '30', window_days: '3', closure_auto: true,
})
const { dirty, settle, discard } = useFormDraft({ ...toRefs(form) })
const effortChoices = ALL_EFFORTS.map((e) => ({ value: e, label: EFFORT_LABELS[e] }))
const loading = ref(true)
const loadError = ref<string | null>(null)
const saving = ref(false)
const saved = ref(false)
const error = ref<string | null>(null)
const startError = ref<string | null>(null)
const runs = ref<DigestRun[]>([])
const runsError = ref<string | null>(null)
const open = ref<Record<number, boolean>>({})
const starting = ref(false)

const ready = computed(() => !loading.value && loadError.value === null)
const running = computed(() => digest.status?.running ?? false)
const statusText = computed(() => digestStatusText(digest.status))
// The saved model stays selectable even when the SDK list no longer has it.
const modelOptions = computed(() => {
  const list = models.models.map((m) => ({ value: m.value, label: m.displayName || m.value }))
  if (form.model && !list.some((m) => m.value === form.model)) list.unshift({ value: form.model, label: form.model })
  return list
})

function fill(config: DigestConfig) {
  form.enabled = config.enabled
  form.model = config.model
  form.effort = config.effort
  form.extra_instructions = config.extra_instructions
  form.interval_minutes = String(config.interval_minutes)
  form.min_new_messages = String(config.min_new_messages)
  form.open_turn_minutes = String(config.open_turn_minutes)
  form.window_days = String(config.window_days)
  form.closure_auto = config.closure_auto ?? true
  settle()
}

async function loadRuns() {
  try {
    runs.value = await listDigestRuns()
    runsError.value = null
  } catch (e) {
    runsError.value = errorMessage(e)
  }
}

async function load() {
  loading.value = true
  loadError.value = null
  try {
    const state = await getDigestConfig()
    fill(state.config)
    digest.applyStatus(state.status)
    saved.value = false
  } catch (e) {
    loadError.value = errorMessage(e)
  } finally {
    loading.value = false
  }
  void models.ensure()
  void loadRuns()
}

watch(form, () => { saved.value = false })
// A pass finished: its line in the log changed.
watch(running, (now, before) => { if (before && !now) void loadRuns() })

async function save() {
  if (!ready.value || saving.value) return
  error.value = null
  saved.value = false
  const problem = digestConfigProblem(form)
  if (problem) {
    error.value = problem
    return
  }
  saving.value = true
  try {
    const state = await putDigestConfig({
      enabled: form.enabled,
      model: form.model,
      effort: form.effort,
      extra_instructions: form.extra_instructions,
      interval_minutes: Number(form.interval_minutes),
      min_new_messages: Number(form.min_new_messages),
      open_turn_minutes: Number(form.open_turn_minutes),
      window_days: Number(form.window_days),
      closure_auto: form.closure_auto,
    })
    fill(state.config)
    digest.applyStatus(state.status)
    await nextTick() // let the form watcher run before confirming
    saved.value = true
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    saving.value = false
  }
}

async function runNow() {
  if (running.value || starting.value) return
  starting.value = true
  startError.value = null
  try {
    digest.applyStatus(await runDigest())
  } catch (e) {
    startError.value = errorMessage(e)
  } finally {
    starting.value = false
  }
}

onMounted(load)

function drop() {
  error.value = null
  discard()
}

function readText(run: DigestRun): string {
  const read = run.read_count === 1 ? '1 conversa lida' : `${run.read_count} conversas lidas`
  return run.skipped_count ? `${read}, ${run.skipped_count} ${run.skipped_count === 1 ? 'pulada' : 'puladas'}` : read
}
function failureText(run: DigestRun): string {
  const errors = run.errors.length === 1 ? '1 erro' : run.errors.length ? `${run.errors.length} erros` : ''
  return [errors, run.stopped ? 'parou' : ''].filter(Boolean).join(', ')
}

const rule = 'flex min-h-12 flex-wrap items-center gap-x-1.5 gap-y-1 border-b border-line py-1.5 text-sm text-fg-muted'
const num = 'field h-9! w-18! px-2! text-center text-sm tabular-nums'
</script>

<template>
  <div class="flex flex-col gap-9">
    <form aria-label="Agente de resumos" :aria-busy="loading" @submit.prevent="save">
      <PreferencePage
        title="Agente de resumos"
        lead="Lê as conversas em andamento de tempos em tempos e mantém um resumo em fases de cada uma, em Detalhes e na lista de conversas. Só lê: não roda comandos nem altera arquivos."
        :load-error="loadError && `Não foi possível ler a configuração do agente. ${loadError}`"
        @retry="load"
      >
        <PreferenceSection title="Funcionamento">
          <PreferenceRow label="Resumir as conversas sozinho">
            <template #hint>
              <span class="text-warning-soft">Cada leitura usa a sua assinatura.</span>
              <span data-test="digest-status" role="status" class="block text-fg">{{ statusText }}</span>
            </template>
            <button type="button" data-test="digest-run" :class="BTN" :disabled="!ready || running || starting" @click="runNow">Rodar agora</button>
            <ToggleSwitch id="digest-enabled" v-model="form.enabled" label="Agente de resumos ligado" :disabled="!ready" />
          </PreferenceRow>
          <p v-if="startError" role="alert" :class="ERROR" class="pt-3">{{ startError }}</p>
          <PreferenceRow
            label="Verificar entrega automaticamente"
            hint="Confere se a conversa pode ser fechada alguns minutos depois de o turno terminar. Desligada, a verificação só roda pelo Resumir agora."
          >
            <ToggleSwitch id="digest-closure-auto" v-model="form.closure_auto" label="Verificar entrega automaticamente" :disabled="!ready" />
          </PreferenceRow>
        </PreferenceSection>

        <PreferenceSection title="Como ele lê">
          <PreferenceRow label="Modelo" control-id="digest-model">
            <select id="digest-model" v-model="form.model" :disabled="!ready" class="field h-10 w-auto! max-w-full text-sm">
              <option v-for="m in modelOptions" :key="m.value" :value="m.value">{{ m.label }}</option>
            </select>
          </PreferenceRow>
          <PreferenceRow label="Raciocínio" hint="Quanto mais leve, menos da assinatura cada leitura gasta." stack>
            <ChoiceList v-model="form.effort" data-test="digest-effort" label="Raciocínio" hide-label :options="effortChoices" :disabled="!ready" test="digest-effort-option" />
          </PreferenceRow>
          <TextField
            v-model="form.extra_instructions"
            class="pt-3.5"
            label="Instruções extras"
            hint="Somadas às regras fixas do agente. Por exemplo: cite sempre o número da tarefa."
            multiline
            :rows="3"
            :max="MAX_INSTRUCTIONS"
            :disabled="!ready"
            test="digest-instructions"
          />
        </PreferenceSection>

        <PreferenceSection title="Quando ele lê">
          <div data-test="digest-rule" :class="rule">
            Passa a cada
            <input id="digest-interval" v-model="form.interval_minutes" aria-label="Intervalo em minutos" type="number" inputmode="numeric" min="2" max="240" step="1" :disabled="!ready" :class="num" />
            minutos.
          </div>
          <div data-test="digest-rule" :class="rule">
            Relê uma conversa quando ela tem pelo menos
            <input id="digest-min" v-model="form.min_new_messages" aria-label="Mínimo de mensagens novas" type="number" inputmode="numeric" min="1" max="500" step="1" :disabled="!ready" :class="num" />
            mensagens novas e o turno terminou,
          </div>
          <div data-test="digest-rule" :class="rule">
            ou quando o turno está aberto há mais de
            <input id="digest-open-turn" v-model="form.open_turn_minutes" aria-label="Teto com turno aberto, em minutos" type="number" inputmode="numeric" min="5" max="480" step="1" :disabled="!ready" :class="num" />
            minutos.
          </div>
          <div data-test="digest-rule" :class="rule">
            Ignora conversas finalizadas ou paradas há mais de
            <input id="digest-window" v-model="form.window_days" aria-label="Janela em dias" type="number" inputmode="numeric" min="1" max="30" step="1" :disabled="!ready" :class="num" />
            dias.
          </div>
        </PreferenceSection>
      </PreferencePage>

      <PreferenceSaveBar :dirty="dirty" :saving="saving" :saved="saved" :error="error" saved-text="Configuração salva" saved-test="digest-saved" @save="save" @discard="drop" />
    </form>

    <PreferenceSection title="Últimas passadas" class="max-w-3xl">
      <p v-if="runsError" role="alert" :class="ERROR" class="pt-3">{{ runsError }}</p>
      <p v-else-if="runs.length === 0" class="m-0 pt-3 text-sm text-fg-muted">Nenhuma passada ainda. Ligue o agente ou use Rodar agora.</p>
      <ul v-else data-test="digest-runs" class="m-0 list-none p-0">
        <li v-for="run in runs" :key="run.id" class="border-b border-line">
          <div data-test="digest-run-row" class="flex min-h-11 flex-wrap items-center gap-x-4 gap-y-0.5 py-2 text-sm">
            <span class="w-24 shrink-0 text-fg">{{ formatActivity(run.started_at) }}</span>
            <span class="min-w-32 flex-1 text-fg-muted">{{ TRIGGER_LABELS[run.trigger] }}</span>
            <span class="text-fg-muted tabular-nums">{{ readText(run) }}</span>
            <button
              v-if="run.errors.length || run.stopped"
              type="button"
              data-test="digest-run-toggle"
              :aria-expanded="!!open[run.id]"
              class="inline-flex min-h-8 cursor-pointer items-center gap-1 rounded-md border-0 bg-transparent px-1.5 text-sm text-diff-del-fg hover:bg-card focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:min-h-11"
              @click="open = { ...open, [run.id]: !open[run.id] }"
            >{{ failureText(run) }}<IconChevron :size="12" :open="!!open[run.id]" /></button>
          </div>
          <div v-if="open[run.id]" data-test="digest-run-details" class="flex flex-col gap-1 pb-3 text-[0.8125rem] leading-relaxed text-fg-muted">
            <p v-if="run.stopped" class="m-0">Parou: {{ run.stopped }}</p>
            <p v-for="e in run.errors" :key="e.session_id" class="m-0 break-words"><span class="text-fg">{{ e.title }}</span>: {{ e.message }}</p>
          </div>
        </li>
      </ul>
    </PreferenceSection>
  </div>
</template>
