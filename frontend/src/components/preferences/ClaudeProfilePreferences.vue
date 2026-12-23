<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { errorMessage, request } from '../../api/http'
import { BTN, BTN_QUIET, ERROR } from '../ui/buttonStyles'

interface ProfileState {
  active_folder: string
  default_folder: string
  selected_folder: string | null
  restart_required: boolean
}
const state = ref<ProfileState | null>(null)
const folder = ref('')
const busy = ref(true)
const error = ref<string | null>(null)
const saved = ref(false)

function accept(value: ProfileState) {
  state.value = value
  folder.value = value.selected_folder ?? ''
}
async function load() {
  busy.value = true
  error.value = null
  try {
    accept(await request<ProfileState>('GET', '/api/claude-profile'))
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    busy.value = false
  }
}
async function save(value: string | null) {
  if (busy.value) return
  busy.value = true
  saved.value = false
  error.value = null
  try {
    accept(await request<ProfileState>('PUT', '/api/claude-profile', { folder: value }))
    saved.value = true
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    busy.value = false
  }
}
onMounted(load)
</script>

<template>
  <section id="claude-authentication" tabindex="-1" aria-label="Pasta do Claude" class="flex flex-col gap-3 border-b border-line py-4 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-primary" :aria-busy="busy">
    <div>
      <label for="pref-claude-folder" class="text-sm font-medium text-fg">Pasta de autenticação</label>
      <p id="pref-claude-folder-help" class="m-0 mt-0.5 max-w-[68ch] text-[0.8125rem] leading-relaxed text-fg-muted">
        Para usar uma chave de API no lugar da assinatura, indique uma pasta já existente, dentro da sua pasta pessoal, com a chave no
        <code class="font-mono text-xs text-fg">settings.json</code> ou um <code class="font-mono text-xs text-fg">apiKeyHelper</code>.
        Suas conversas, projetos e preferências continuam os mesmos. Enquanto ela estiver escolhida, o consumo da assinatura não aparece.
      </p>
    </div>
    <div class="flex max-w-xl flex-wrap items-center gap-2">
      <input
        id="pref-claude-folder"
        v-model="folder"
        type="text"
        autocomplete="off"
        spellcheck="false"
        placeholder="~/.claude-api"
        :disabled="busy"
        aria-describedby="pref-claude-folder-help"
        class="field h-10 flex-1 basis-60 font-mono text-[0.8125rem]"
        @input="saved = false"
        @keydown.enter.prevent="save(folder)"
      />
      <button type="button" data-test="profile-save" :disabled="busy || !folder" :class="BTN" @click="save(folder)">Usar esta pasta</button>
      <button type="button" data-test="profile-reset" :disabled="busy" :class="BTN_QUIET" @click="save(null)">Usar pasta padrão</button>
    </div>
    <p v-if="state" data-test="profile-active" class="m-0 text-[0.8125rem] break-all text-fg-muted">
      Em uso agora: <span class="font-mono text-xs text-fg">{{ state.active_folder }}</span>
    </p>
    <p v-if="error" role="alert" :class="ERROR">{{ error }}</p>
    <p v-if="state?.restart_required" role="status" class="m-0 max-w-[68ch] text-sm text-warning-soft">
      Reinicie o Maestro para usar a autenticação de {{ state.selected_folder ?? state.default_folder }}.
      O que já está aberto continua com a anterior até ser encerrado. O histórico fica no mesmo lugar.
    </p>
    <p v-else-if="saved" role="status" class="m-0 text-sm text-ok-soft">Pasta salva.</p>
  </section>
</template>
