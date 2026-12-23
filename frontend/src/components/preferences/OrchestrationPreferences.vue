<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { errorMessage } from '../../api/http'
import {
  getOrchestrationSettings,
  getOrchestrationSkill,
  installOrchestrationSkill,
  putOrchestrationSettings,
  type OrchestrationSettings,
  type OrchestrationSkill,
} from '../../api/orchestration'
import { BTN, ERROR } from '../ui/buttonStyles'
import IconCheck from '../icons/IconCheck.vue'
import ToggleSwitch from '../ui/ToggleSwitch.vue'
import PreferencePage from './PreferencePage.vue'
import PreferenceRow from './PreferenceRow.vue'
import PreferenceSection from './PreferenceSection.vue'

const MIN_DEPTH = 1
const MAX_DEPTH = 99
const DEPTH_PROBLEM = `A profundidade precisa ser um número inteiro de ${MIN_DEPTH} a ${MAX_DEPTH}.`

// `saved` is what the backend last confirmed; `form` is what the screen shows. A choice the backend refuses goes back to `saved`.
const saved = reactive<OrchestrationSettings>({ nested_worker_max_depth: 4, worker_auto_release: true, coordinator_approvals: false })
const form = reactive<OrchestrationSettings>({ ...saved })
const depthText = ref('4')
const loading = ref(true)
const loadError = ref<string | null>(null)
const error = ref<string | null>(null)

const skill = ref<OrchestrationSkill | null>(null)
const installing = ref(false)
const skillError = ref<string | null>(null)
const justInstalled = ref(false)

const ready = computed(() => !loading.value && loadError.value === null)
const skillInstalled = computed(() => skill.value?.installed ?? false)
const skillCurrent = computed(() => skill.value?.installed === true && skill.value.current)

function adopt<K extends keyof OrchestrationSettings>(key: K, value: OrchestrationSettings[K]) {
  saved[key] = value
  form[key] = value
  if (key === 'nested_worker_max_depth') depthText.value = String(value)
}

async function load() {
  loading.value = true
  loadError.value = null
  try {
    const current = await getOrchestrationSettings()
    adopt('nested_worker_max_depth', current.nested_worker_max_depth)
    adopt('worker_auto_release', current.worker_auto_release)
    adopt('coordinator_approvals', current.coordinator_approvals)
    error.value = null
  } catch (e) {
    loadError.value = errorMessage(e)
  } finally {
    loading.value = false
  }
  try {
    skill.value = await getOrchestrationSkill()
    skillError.value = null
  } catch (e) {
    skillError.value = errorMessage(e)
  }
}

onMounted(load)

/** Saves one option as soon as the person changes it; only that key is sent. Returns whether the backend accepted it. */
async function save<K extends keyof OrchestrationSettings>(key: K, value: OrchestrationSettings[K]): Promise<boolean> {
  error.value = null
  try {
    const stored = await putOrchestrationSettings({ [key]: value } as Partial<OrchestrationSettings>)
    adopt(key, stored[key])
    return true
  } catch (e) {
    error.value = errorMessage(e)
    return false
  }
}

async function toggle(key: 'worker_auto_release' | 'coordinator_approvals', value: boolean) {
  if (!ready.value) return
  form[key] = value
  if (!(await save(key, value))) form[key] = saved[key]
}

let depthInFlight: number | null = null

// The depth is saved when the person confirms (Enter or leaving the field), not on every key.
async function commitDepth() {
  if (!ready.value) return
  const text = depthText.value.trim()
  const depth = /^\d+$/.test(text) ? Number(text) : NaN
  if (!Number.isInteger(depth) || depth < MIN_DEPTH || depth > MAX_DEPTH) {
    error.value = DEPTH_PROBLEM
    return
  }
  if (depth === saved.nested_worker_max_depth) {
    error.value = null
    depthText.value = String(depth)
    return
  }
  if (depth === depthInFlight) return // the same confirmation twice (Enter, then leaving the field)
  depthInFlight = depth
  form.nested_worker_max_depth = depth
  const ok = await save('nested_worker_max_depth', depth)
  depthInFlight = null
  // The backend refused: the field keeps what was typed so it can be fixed.
  if (!ok) form.nested_worker_max_depth = saved.nested_worker_max_depth
}

async function installSkill() {
  if (installing.value) return
  installing.value = true
  skillError.value = null
  try {
    skill.value = await installOrchestrationSkill()
    justInstalled.value = true
  } catch (e) {
    skillError.value = errorMessage(e)
  } finally {
    installing.value = false
  }
}
</script>

<template>
  <PreferencePage
    title="Orquestração de agentes"
    lead="Uma conversa divide um trabalho grande e abre outras conversas, os ajudantes, para fazer as partes. O que você mudar aqui vale na hora."
    :load-error="loadError && `Não foi possível ler as configurações da orquestração. ${loadError}`"
    error-test="orch-load-error"
    retry-test="orch-retry"
    :aria-busy="loading"
    @retry="load"
  >
    <PreferenceSection title="Regras">
      <PreferenceRow label="Quantos níveis de ajudantes" control-id="orch-depth" hint="Quantas vezes um ajudante pode abrir os próprios ajudantes. Com 1, só a conversa que coordena abre outras.">
        <input
          id="orch-depth"
          :value="depthText"
          data-test="orch-depth"
          type="number"
          inputmode="numeric"
          :min="MIN_DEPTH"
          :max="MAX_DEPTH"
          step="1"
          :disabled="!ready"
          class="field h-10 w-20! text-center text-sm tabular-nums"
          @input="depthText = ($event.target as HTMLInputElement).value"
          @change="commitDepth"
        />
      </PreferenceRow>
      <PreferenceRow label="Fechar ajudantes que terminaram" hint="Fecha a conversa 2 minutos depois que ela termina, a menos que você escolha Manter aberta. Se ela voltar a trabalhar, os 2 minutos recomeçam.">
        <ToggleSwitch id="orch-auto-release" :model-value="form.worker_auto_release" label="Fechar ajudantes que terminaram" :disabled="!ready" @update:model-value="toggle('worker_auto_release', $event)" />
      </PreferenceRow>
      <PreferenceRow label="Deixar quem coordena aprovar permissões" hint="A conversa que coordena pode permitir o pedido de um ajudante, com um motivo. Você continua vendo Permitir e Negar, e vale a primeira resposta.">
        <ToggleSwitch id="orch-approvals" :model-value="form.coordinator_approvals" label="Deixar quem coordena aprovar permissões" :disabled="!ready" @update:model-value="toggle('coordinator_approvals', $event)" />
      </PreferenceRow>
      <p v-if="error" role="alert" :class="ERROR" class="pt-3">{{ error }}</p>
    </PreferenceSection>

    <PreferenceSection title="Como usar" hint="Numa conversa de projeto, peça ao Claude para orquestrar a tarefa. Ele divide em partes e abre os ajudantes; você acompanha tudo na faixa acima do campo de mensagem e responde às permissões ali mesmo.">
      <PreferenceRow label="Instruções de orquestração">
        <template #hint>
          Uma skill que ensina o Claude a usar <code class="font-mono text-xs text-fg">maestro orchestration</code>.<template v-if="skill"> Fica em <span data-test="orch-skill-path" class="font-mono text-xs break-all">{{ skill.path }}</span>.</template>
        </template>
        <span v-if="skillCurrent || justInstalled && skillInstalled" data-test="orch-skill-status" role="status" class="inline-flex items-center gap-1 text-sm text-ok-soft"><IconCheck :size="14" />Instalada.</span>
        <button type="button" data-test="orch-skill-install" :class="BTN" :disabled="installing" @click="installSkill">{{ skillInstalled ? 'Reinstalar' : 'Instalar' }}</button>
      </PreferenceRow>
      <p v-if="skillError" data-test="orch-skill-error" role="alert" :class="ERROR" class="pt-3">{{ skillError }}</p>
    </PreferenceSection>
  </PreferencePage>
</template>
