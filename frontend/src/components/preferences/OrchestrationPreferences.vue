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
import ToggleSwitch from '../ui/ToggleSwitch.vue'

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

const label = 'font-mono text-xs tracking-[0.08em] text-fg-subtle uppercase'
const row = 'flex items-center gap-4 border-b border-line py-3'
const num = 'h-[30px] w-16 rounded-lg border border-line-strong bg-elevated px-2 text-center font-mono text-sm text-fg outline-none focus:border-fg-muted focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:opacity-40'
</script>

<template>
  <div class="flex flex-col">
    <div v-if="loadError" data-test="orch-load-error" class="flex flex-col items-start gap-3 px-7 pt-6">
      <p role="alert" class="m-0 w-full rounded-lg border border-diff-del-fg/40 bg-diff-del-bg px-3.5 py-2.5 text-sm text-diff-del-fg">
        Não foi possível ler as configurações da orquestração. {{ loadError }}
      </p>
      <button type="button" data-test="orch-retry" class="h-11 rounded-lg border border-line-strong px-4 font-medium text-fg hover:bg-card focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary" @click="load">Tentar de novo</button>
    </div>

    <div class="flex flex-col gap-6 px-7 py-6" :aria-busy="loading">
      <div class="flex flex-col gap-1">
        <h2 class="m-0 text-base font-semibold text-fg">Orquestração de agentes</h2>
        <p class="m-0 text-xs text-fg-muted">
          Coordene vários agentes pelo Maestro: uma conversa divide o trabalho e outras conversas, os workers, fazem as partes.
        </p>
      </div>

      <section class="flex flex-col" aria-labelledby="orch-options-title">
        <h2 id="orch-options-title" :class="[label, 'm-0 flex h-7 items-center border-b border-line-strong']">Opções</h2>
        <div :class="row">
          <div class="flex-1">
            <label for="orch-depth" class="text-sm font-medium text-fg">Profundidade de workers aninhados</label>
            <p class="m-0 text-xs text-fg-muted">Quantas gerações de workers podem abrir os próprios workers. 1 deixa a árvore de agentes plana.</p>
          </div>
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
            :class="num"
            @input="depthText = ($event.target as HTMLInputElement).value"
            @change="commitDepth"
          />
        </div>
        <div :class="row">
          <div class="flex-1">
            <div class="text-sm font-medium text-fg">Fechar workers que terminaram</div>
            <p class="m-0 text-xs text-fg-muted">Fecha a conversa de um worker 2 minutos depois que ele termina, a menos que você escolha Manter aberta. Se ele voltar a trabalhar, os 2 minutos recomeçam quando terminar.</p>
          </div>
          <ToggleSwitch id="orch-auto-release" :model-value="form.worker_auto_release" label="Fechar workers que terminaram" :disabled="!ready" @update:model-value="toggle('worker_auto_release', $event)" />
        </div>
        <div :class="row">
          <div class="flex-1">
            <div class="text-sm font-medium text-fg">Deixar o coordenador aprovar permissões dos workers</div>
            <p class="m-0 text-xs text-fg-muted">Um agente coordenador pode permitir um pedido de permissão de um worker, com um motivo. Você continua vendo Permitir e Negar, e vale a primeira resposta.</p>
          </div>
          <ToggleSwitch id="orch-approvals" :model-value="form.coordinator_approvals" label="Deixar o coordenador aprovar permissões dos workers" :disabled="!ready" @update:model-value="toggle('coordinator_approvals', $event)" />
        </div>
        <p v-if="error" role="alert" class="mt-3 mb-0 rounded-lg border border-diff-del-fg/40 bg-diff-del-bg px-3.5 py-2.5 text-sm text-diff-del-fg">{{ error }}</p>
      </section>

      <section class="flex flex-col" aria-labelledby="orch-skill-title">
        <h2 id="orch-skill-title" :class="[label, 'm-0 flex h-7 items-center border-b border-line-strong']">Skill de orquestração</h2>
        <div :class="[row, 'flex-wrap']">
          <div class="min-w-48 flex-1">
            <p class="m-0 text-xs text-fg-muted">
              Ensina o Claude a usar <code class="font-mono">maestro orchestration</code>.<template v-if="skill"> Fica em <span data-test="orch-skill-path" class="font-mono break-all">{{ skill.path }}</span>.</template>
            </p>
          </div>
          <span v-if="skillCurrent || justInstalled && skillInstalled" data-test="orch-skill-status" role="status" class="font-mono text-xs text-primary-soft">Instalada.</span>
          <button
            type="button"
            data-test="orch-skill-install"
            class="h-9 rounded-lg border border-line-strong px-3.5 text-sm font-medium text-fg hover:bg-card focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-not-allowed disabled:opacity-40"
            :disabled="installing"
            @click="installSkill"
          >{{ skillInstalled ? 'Reinstalar' : 'Instalar a skill' }}</button>
        </div>
        <p v-if="skillError" data-test="orch-skill-error" role="alert" class="mt-3 mb-0 rounded-lg border border-diff-del-fg/40 bg-diff-del-bg px-3.5 py-2.5 text-sm text-diff-del-fg">{{ skillError }}</p>
      </section>

      <section class="flex flex-col gap-1" aria-labelledby="orch-how-title">
        <h2 id="orch-how-title" :class="[label, 'm-0 flex h-7 items-center border-b border-line-strong']">Como usar</h2>
        <p class="m-0 pt-2 text-xs text-fg-muted">
          Numa conversa de projeto, peça ao Claude para orquestrar a tarefa. Ele cria um Run, divide em Tasks e abre workers; você acompanha tudo pela pílula acima do campo de digitação e responde às permissões ali mesmo.
        </p>
      </section>
    </div>
  </div>
</template>
