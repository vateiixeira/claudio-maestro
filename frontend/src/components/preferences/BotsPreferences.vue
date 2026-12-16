<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getBotsSettings, putBotsSettings } from '../../api/bots'
import { errorMessage } from '../../api/http'
import { confirmLeave } from '../../bots/leaveGuard'
import { fill } from '../../bots/texts'
import { SECTION_NEW_BOT } from '../../bots/textsSidebar'
import {
  PREFS_ASK_NEW_HOME_CHAT, PREFS_ASK_NEW_HOME_CHAT_DESCRIPTION, PREFS_DESCRIPTION, PREFS_EMPTY, PREFS_ENABLE,
  PREFS_ENABLE_DESCRIPTION, PREFS_STATE_ACTIVE, PREFS_STATE_PAUSED, PREFS_TITLE, SETTINGS_BACK_TO_BOTS, SETTINGS_PAGE_TITLE,
} from '../../bots/textsSettings'
import { PREFS_ASK_DELETE_AUTOMATION, PREFS_ASK_DELETE_AUTOMATION_HELP } from '../../automations/texts'
import { useBotsStore } from '../../stores/bots'
import { useNewBotStore } from '../../stores/newBot'
import type { BotsSettings } from '../../types/api'
import BotAvatar from '../bots/BotAvatar.vue'
import BotSettings from '../bots/BotSettings.vue'
import IconBack from '../icons/IconBack.vue'
import IconPlus from '../icons/IconPlus.vue'
import ToggleSwitch from '../ui/ToggleSwitch.vue'

// Preferences → Bots: the two global switches and the list of the bots. A bot of the list opens its settings right here
// (`?aba=bots&bot=<id>`), with a way back. Each switch saves by itself, as in `OrchestrationPreferences`.
const route = useRoute()
const router = useRouter()
const store = useBotsStore()
const newBot = useNewBotStore()

// `saved` is what the backend last confirmed; `form` is what the screen shows. A switch the backend refuses goes back to `saved`.
const saved = reactive<BotsSettings>({ enabled: true, confirm_new_home: true, confirm_delete_automation: true })
const form = reactive<BotsSettings>({ ...saved })
const loading = ref(true)
const loadError = ref<string | null>(null)
const error = ref<string | null>(null)

const ready = computed(() => !loading.value && loadError.value === null)

function adopt(current: BotsSettings) {
  saved.enabled = form.enabled = current.enabled
  saved.confirm_new_home = form.confirm_new_home = current.confirm_new_home
  saved.confirm_delete_automation = form.confirm_delete_automation = current.confirm_delete_automation
  store.settings = { ...current }
}

async function load() {
  loading.value = true
  loadError.value = null
  try {
    adopt(await getBotsSettings())
    error.value = null
  } catch (e) {
    loadError.value = errorMessage(e)
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  void load()
  store.ensureLoaded().catch(() => {})
})

/** Saves one switch as soon as the person changes it; only that key is sent. */
async function toggle(key: keyof BotsSettings, value: boolean) {
  if (!ready.value) return
  error.value = null
  form[key] = value
  try {
    adopt(await putBotsSettings({ [key]: value }))
  } catch (e) {
    error.value = errorMessage(e)
    form[key] = saved[key]
  }
}

// --- The bot being edited ------------------------------------------------------------------------------

const openId = computed(() => (typeof route.query.bot === 'string' && route.query.bot ? route.query.bot : null))
// A bot that is not in the list (deleted, or a wrong address) shows the list.
const openBot = computed(() => (openId.value ? store.byId(openId.value) ?? null : null))

function openSettings(botId: string) {
  void router.push({ query: { ...route.query, bot: botId } })
}

function backToList() {
  const { bot: _bot, ...rest } = route.query
  void router.push({ query: rest })
}

// Leaving the settings of a bot (back, another tab, another page) can lose a soul that waits for a choice: it asks first.
const removeGuard = router.beforeEach(async (to, from) => {
  if (from.path !== route.path || typeof from.query.bot !== 'string' || !from.query.bot) return true
  if (to.path === from.path && to.query.aba === from.query.aba && to.query.bot === from.query.bot) return true
  return (await confirmLeave()) ? true : false
})
onBeforeUnmount(removeGuard)

const label = 'font-mono text-xs tracking-[0.08em] text-fg-subtle uppercase'
const row = 'flex items-center gap-4 border-b border-line py-3'
</script>

<template>
  <div class="flex flex-col">
    <div v-if="loadError" data-test="bots-load-error" class="flex flex-col items-start gap-3 px-7 pt-6">
      <p role="alert" class="m-0 w-full rounded-lg border border-diff-del-fg/40 bg-diff-del-bg px-3.5 py-2.5 text-sm text-diff-del-fg">{{ loadError }}</p>
      <button type="button" data-test="bots-retry" class="h-11 rounded-lg border border-line-strong px-4 font-medium text-fg hover:bg-card focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary" @click="load">Tentar de novo</button>
    </div>

    <div v-if="openBot" class="flex flex-col gap-4 px-7 py-6">
      <div class="flex flex-col gap-2">
        <button
          type="button"
          data-test="bots-back"
          class="inline-flex h-8 w-fit cursor-pointer items-center gap-1 rounded-md border-0 bg-transparent px-1 text-sm text-fg-muted hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
          @click="backToList"
        ><IconBack :size="14" />{{ SETTINGS_BACK_TO_BOTS }}</button>
        <h2 class="m-0 text-base font-semibold text-fg">{{ fill(SETTINGS_PAGE_TITLE, { name: openBot.name }) }}</h2>
      </div>
      <div class="max-w-[560px] rounded-lg border border-line">
        <BotSettings :key="openBot.id" :bot-id="openBot.id" @deleted="backToList" />
      </div>
    </div>

    <div v-else class="flex flex-col gap-6 px-7 py-6" :aria-busy="loading">
      <div class="flex flex-col gap-1">
        <h2 class="m-0 text-base font-semibold text-fg">{{ PREFS_TITLE }}</h2>
        <p class="m-0 text-xs text-fg-muted">{{ PREFS_DESCRIPTION }}</p>
      </div>

      <section class="flex flex-col">
        <div :class="row">
          <div class="flex-1">
            <div class="text-sm font-medium text-fg">{{ PREFS_ENABLE }}</div>
            <p class="m-0 text-xs text-fg-muted">{{ PREFS_ENABLE_DESCRIPTION }}</p>
          </div>
          <ToggleSwitch data-test="bots-enable" :model-value="form.enabled" :label="PREFS_ENABLE" :disabled="!ready" @update:model-value="toggle('enabled', $event)" />
        </div>
        <div v-if="form.enabled" :class="row">
          <div class="flex-1">
            <div class="text-sm font-medium text-fg">{{ PREFS_ASK_NEW_HOME_CHAT }}</div>
            <p class="m-0 text-xs text-fg-muted">{{ PREFS_ASK_NEW_HOME_CHAT_DESCRIPTION }}</p>
          </div>
          <ToggleSwitch data-test="bots-ask-new-home-chat" :model-value="form.confirm_new_home" :label="PREFS_ASK_NEW_HOME_CHAT" :disabled="!ready" @update:model-value="toggle('confirm_new_home', $event)" />
        </div>
        <div v-if="form.enabled" :class="row">
          <div class="flex-1">
            <div class="text-sm font-medium text-fg">{{ PREFS_ASK_DELETE_AUTOMATION }}</div>
            <p class="m-0 text-xs text-fg-muted">{{ PREFS_ASK_DELETE_AUTOMATION_HELP }}</p>
          </div>
          <ToggleSwitch data-test="bots-ask-delete-automation" :model-value="form.confirm_delete_automation" :label="PREFS_ASK_DELETE_AUTOMATION" :disabled="!ready" @update:model-value="toggle('confirm_delete_automation', $event)" />
        </div>
        <p v-if="error" data-test="bots-error" role="alert" class="mt-3 mb-0 rounded-lg border border-diff-del-fg/40 bg-diff-del-bg px-3.5 py-2.5 text-sm text-diff-del-fg">{{ error }}</p>
      </section>

      <section v-if="form.enabled" data-test="bots-list" class="flex flex-col" aria-labelledby="bots-list-title">
        <div class="flex items-center border-b border-line-strong">
          <h2 id="bots-list-title" :class="[label, 'm-0 flex h-7 grow items-center']">{{ PREFS_TITLE }}</h2>
          <button
            type="button"
            data-test="bots-new"
            class="inline-flex h-7 cursor-pointer items-center gap-1 rounded-md border-0 bg-transparent px-2 text-xs font-medium text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
            @click="newBot.open($event.currentTarget as HTMLElement)"
          ><IconPlus :size="12" />{{ SECTION_NEW_BOT }}</button>
        </div>
        <p v-if="store.bots.length === 0" data-test="bots-empty" class="m-0 py-3 text-sm text-fg-muted">{{ PREFS_EMPTY }}</p>
        <ul v-else class="m-0 flex list-none flex-col p-0">
          <li v-for="bot in store.bots" :key="bot.id" class="border-b border-line">
            <button
              type="button"
              data-test="bots-row"
              class="flex w-full cursor-pointer items-center gap-3 rounded-md border-0 bg-transparent px-1 py-2.5 text-left hover:bg-card focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary"
              @click="openSettings(bot.id)"
            >
              <BotAvatar :bot="bot" :size="32" decorative />
              <span class="flex min-w-0 grow flex-col">
                <span class="truncate text-sm font-medium text-fg">{{ bot.name }}</span>
                <span v-if="bot.description" class="truncate text-xs text-fg-muted">{{ bot.description }}</span>
              </span>
              <span class="shrink-0 font-mono text-xs" :class="bot.paused ? 'text-fg-subtle' : 'text-primary-soft'">{{ bot.paused ? PREFS_STATE_PAUSED : PREFS_STATE_ACTIVE }}</span>
            </button>
          </li>
        </ul>
      </section>
    </div>
  </div>
</template>
