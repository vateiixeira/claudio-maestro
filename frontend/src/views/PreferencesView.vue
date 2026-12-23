<script setup lang="ts">
import { computed, nextTick, onMounted, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import IconBack from '../components/icons/IconBack.vue'
import IconChevron from '../components/icons/IconChevron.vue'
import AppearancePreferences from '../components/preferences/AppearancePreferences.vue'
import BotsPreferences from '../components/preferences/BotsPreferences.vue'
import ConversationPreferences from '../components/preferences/ConversationPreferences.vue'
import DigestAgentPreferences from '../components/preferences/DigestAgentPreferences.vue'
import ExecutionPreferences from '../components/preferences/ExecutionPreferences.vue'
import GeneralPreferences from '../components/preferences/GeneralPreferences.vue'
import LabelPreferences from '../components/preferences/LabelPreferences.vue'
import NotificationPreferences from '../components/preferences/NotificationPreferences.vue'
import OrchestrationPreferences from '../components/preferences/OrchestrationPreferences.vue'

// Nine subjects in three groups. Small line icons keep the index easy to scan; `hint` is what a phone writes under each name.
const GROUPS = [
  {
    label: 'Interface',
    tabs: [
      { id: 'geral', label: 'Geral', test: 'tab-general', hint: 'Editor, lista de conversas e versão', icon: 'M4 6h16M4 12h16M4 18h10' },
      { id: 'aparencia', label: 'Aparência', test: 'tab-appearance', hint: 'Tema e tamanho do texto', icon: 'M12 3a9 9 0 1 0 0 18c1.5 0 2-1 1.4-2.2-.7-1.4.2-2.8 1.6-2.8H17a4 4 0 0 0 4-4c0-5-4-9-9-9Z M7.5 10.5h.01M12 7h.01M16.5 10.5h.01' },
    ],
  },
  {
    label: 'Conversas',
    tabs: [
      { id: 'conversas', label: 'Conversas', test: 'tab-conversations', hint: 'Claude, Kimi, Codex e como cada um começa', icon: 'M21 12a8 8 0 0 1-8 8H4l2-3a8 8 0 1 1 15-5Z' },
      { id: 'etiquetas', label: 'Etiquetas', test: 'tab-labels', hint: 'Criar, renomear e trocar a cor', icon: 'M3 12V5a2 2 0 0 1 2-2h7l9 9-9 9-9-9Z M8 8h.01' },
    ],
  },
  {
    label: 'Agente',
    tabs: [
      { id: 'agente', label: 'Agente de resumos', test: 'tab-agent', hint: 'O que resume as conversas sozinho', icon: 'M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1M9 12a3 3 0 1 0 6 0 3 3 0 0 0-6 0Z' },
      { id: 'orquestracao', label: 'Orquestração', test: 'tab-orchestration', hint: 'Conversas que abrem ajudantes', icon: 'M12 5a2 2 0 1 0 0 .01M5 19a2 2 0 1 0 0 .01M19 19a2 2 0 1 0 0 .01M12 7v4M12 11l-6 6M12 11l6 6' },
      { id: 'bots', label: 'Bots', test: 'tab-bots', hint: 'Ligar, criar e configurar cada bot', icon: 'M12 3v3M9 6h6a4 4 0 0 1 4 4v5a4 4 0 0 1-4 4H9a4 4 0 0 1-4-4v-5a4 4 0 0 1 4-4Z M9.5 12h.01M14.5 12h.01M9 16h6' },
      { id: 'execucao', label: 'Execução', test: 'tab-execution', hint: 'Serviço, conexão e versão', icon: 'M5 4l14 8-14 8V4Z' },
      { id: 'notificacoes', label: 'Notificações', test: 'tab-notifications', hint: 'Quando e como avisar você', icon: 'M6 9a6 6 0 1 1 12 0c0 4 1.5 5.5 2 6H4c.5-.5 2-2 2-6Z M10 19a2 2 0 0 0 4 0' },
    ],
  },
] as const
const TABS = GROUPS.flatMap((g) => [...g.tabs])
type Tab = (typeof TABS)[number]['id']

const route = useRoute()
const router = useRouter()
const tab = computed<Tab>(() => TABS.find((t) => t.id === route.query.aba)?.id ?? 'geral')
// On a wide screen the index stays beside the subject. On a phone the address without a subject is the list of subjects,
// and each one opens as a screen of its own.
const inSubject = computed(() => typeof route.query.aba === 'string')

async function focusAuthentication() {
  if (route.hash !== '#claude-authentication' || tab.value !== 'conversas') return
  await nextTick()
  const section = document.getElementById('claude-authentication')
  section?.focus({ preventScroll: true })
  section?.scrollIntoView({ block: 'center' })
}
onMounted(focusAuthentication)
watch(() => route.fullPath, focusAuthentication, { flush: 'post' })

function select(id: Tab) {
  if (id === tab.value && inSubject.value) return
  // The bot opened in "Bots" belongs to that tab only.
  const { bot: _bot, ...rest } = route.query
  const target = { query: { ...rest, aba: id } }
  // From the list of subjects the browser's own "back" returns to it; between subjects the address is only replaced.
  void (inSubject.value ? router.replace(target) : router.push(target))
}

function onKey(event: KeyboardEvent) {
  const forward = event.key === 'ArrowRight' || event.key === 'ArrowDown'
  const back = event.key === 'ArrowLeft' || event.key === 'ArrowUp'
  if (!forward && !back) return
  event.preventDefault()
  const index = TABS.findIndex((t) => t.id === tab.value)
  const next = TABS[(index + (forward ? 1 : TABS.length - 1)) % TABS.length]
  select(next.id)
  requestAnimationFrame(() => document.getElementById(`tab-${next.id}`)?.focus())
}
</script>

<template>
  <div class="mx-auto min-h-full w-full max-w-[1360px] px-4 pt-5 pb-10 sm:px-6 lg:px-10 lg:pt-8">
    <h1 class="m-0 text-[1.625rem] leading-[1.15] font-semibold tracking-[-0.025em] [font-stretch:88%] lg:text-[1.875rem]" :class="{ 'max-lg:sr-only': inSubject }">Preferências</h1>
    <p class="m-0 mt-1.5 text-[0.9375rem] leading-normal text-fg-muted" :class="{ 'max-lg:hidden': inSubject }">Ajustes do app neste computador, por assunto.</p>
    <RouterLink
      v-if="inSubject"
      :to="{ query: {} }"
      data-test="preferences-back"
      class="-ml-1.5 inline-flex h-11 items-center gap-1 rounded-lg px-1.5 text-sm text-fg-muted no-underline hover:text-fg focus-visible:outline-2 focus-visible:outline-primary lg:hidden"
    ><IconBack :size="16" />Preferências</RouterLink>

    <div class="mt-6 flex min-w-0 gap-12 max-lg:mt-4 xl:gap-16">
      <nav
        role="tablist"
        aria-label="Assuntos das preferências"
        aria-orientation="vertical"
        class="flex shrink-0 flex-col gap-6 max-lg:w-full lg:sticky lg:top-6 lg:w-52 lg:self-start"
        :class="{ 'max-lg:hidden': inSubject }"
        @keydown="onKey"
      >
        <div v-for="group in GROUPS" :key="group.label" role="presentation" class="flex flex-col lg:gap-0.5">
          <p class="m-0 text-[0.8125rem] font-medium text-fg-subtle max-lg:border-b max-lg:border-line-strong max-lg:pb-2 lg:px-3 lg:pb-1">{{ group.label }}</p>
          <button
            v-for="t in group.tabs"
            :id="`tab-${t.id}`"
            :key="t.id"
            type="button"
            role="tab"
            :data-test="t.test"
            :aria-selected="tab === t.id"
            :aria-controls="`panel-${t.id}`"
            :tabindex="tab === t.id ? 0 : -1"
            class="flex min-h-9 w-full cursor-pointer items-center gap-2.5 rounded-lg border-0 bg-transparent text-left text-sm focus-visible:outline-2 focus-visible:outline-primary max-lg:min-h-15 max-lg:rounded-none max-lg:border-b max-lg:border-line max-lg:px-1 max-lg:text-fg lg:px-3 pointer-coarse:min-h-11"
            :class="tab === t.id ? 'font-medium text-fg lg:bg-card' : 'text-fg-muted lg:hover:bg-panel lg:hover:text-fg'"
            @click="select(t.id)"
          >
            <svg class="shrink-0" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path :d="t.icon" />
            </svg>
            <span class="min-w-0 flex-1 max-lg:py-2 max-lg:font-medium max-lg:after:block max-lg:after:text-[0.8125rem] max-lg:after:font-normal max-lg:after:text-fg-muted max-lg:after:content-[attr(data-hint)]" :data-hint="t.hint">{{ t.label }}</span>
            <IconChevron :size="16" class="text-fg-subtle lg:hidden" />
          </button>
        </div>
      </nav>
      <section :id="`panel-${tab}`" role="tabpanel" :aria-labelledby="`tab-${tab}`" class="min-w-0 flex-1" :class="{ 'max-lg:hidden': !inSubject }">
        <GeneralPreferences v-if="tab === 'geral'" />
        <AppearancePreferences v-else-if="tab === 'aparencia'" />
        <ConversationPreferences v-else-if="tab === 'conversas'" />
        <LabelPreferences v-else-if="tab === 'etiquetas'" />
        <DigestAgentPreferences v-else-if="tab === 'agente'" />
        <OrchestrationPreferences v-else-if="tab === 'orquestracao'" />
        <BotsPreferences v-else-if="tab === 'bots'" />
        <ExecutionPreferences v-else-if="tab === 'execucao'" />
        <NotificationPreferences v-else />
      </section>
    </div>
  </div>
</template>
