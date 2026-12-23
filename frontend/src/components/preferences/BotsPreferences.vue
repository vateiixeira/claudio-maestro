<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getBotsSettings, putBotsSettings } from '../../api/bots'
import { errorMessage } from '../../api/http'
import { confirmLeave } from '../../bots/leaveGuard'
import { SECTION_NEW_BOT } from '../../bots/textsSidebar'
import {
  PREFS_ASK_NEW_HOME_CHAT, PREFS_ASK_NEW_HOME_CHAT_DESCRIPTION, PREFS_DESCRIPTION, PREFS_EMPTY, PREFS_ENABLE,
  PREFS_ENABLE_DESCRIPTION, PREFS_STATE_ACTIVE, PREFS_STATE_PAUSED, PREFS_TITLE, SETTINGS_BACK_TO_BOTS,
} from '../../bots/textsSettings'
import { PREFS_ASK_DELETE_AUTOMATION, PREFS_ASK_DELETE_AUTOMATION_HELP } from '../../automations/texts'
import { useBotsStore } from '../../stores/bots'
import { useNewBotStore } from '../../stores/newBot'
import type { BotsSettings } from '../../types/api'
import BotAvatar from '../bots/BotAvatar.vue'
import BotSettings from '../bots/BotSettings.vue'
import IconBack from '../icons/IconBack.vue'
import IconPlus from '../icons/IconPlus.vue'
import { BTN, ERROR } from '../ui/buttonStyles'
import IconChevron from '../icons/IconChevron.vue'
import ToggleSwitch from '../ui/ToggleSwitch.vue'
import PreferencePage from './PreferencePage.vue'
import PreferenceRow from './PreferenceRow.vue'
import PreferenceSection from './PreferenceSection.vue'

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
</script>

<template>
  <div class="flex flex-col gap-4">
    <div v-if="openBot" class="flex max-w-3xl flex-col gap-4">
      <button
        type="button"
        data-test="bots-back"
        class="-ml-1 inline-flex h-9 w-fit cursor-pointer items-center gap-1 rounded-lg border-0 bg-transparent px-1.5 text-sm text-fg-muted hover:text-fg focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:h-11"
        @click="backToList"
      ><IconBack :size="14" />{{ SETTINGS_BACK_TO_BOTS }}</button>
      <h2 class="m-0 flex items-center gap-2.5 text-xl leading-tight font-semibold tracking-tight text-fg"><BotAvatar :bot="openBot" :size="28" decorative />{{ openBot.name }}</h2>
      <div v-if="loadError" data-test="bots-load-error" class="flex flex-wrap items-center gap-3">
        <p role="alert" :class="ERROR">{{ loadError }}</p>
        <button type="button" data-test="bots-retry" :class="BTN" @click="load">Tentar de novo</button>
      </div>
      <div class="-mx-4 max-w-2xl"><BotSettings :key="openBot.id" :bot-id="openBot.id" @deleted="backToList" /></div>
    </div>

    <PreferencePage v-else :title="PREFS_TITLE" :lead="PREFS_DESCRIPTION" :load-error="loadError" error-test="bots-load-error" retry-test="bots-retry" :aria-busy="loading" @retry="load">
      <PreferenceSection title="Neste computador">
        <PreferenceRow :label="PREFS_ENABLE" :hint="PREFS_ENABLE_DESCRIPTION">
          <ToggleSwitch data-test="bots-enable" :model-value="form.enabled" :label="PREFS_ENABLE" :disabled="!ready" @update:model-value="toggle('enabled', $event)" />
        </PreferenceRow>
        <template v-if="form.enabled">
          <PreferenceRow :label="PREFS_ASK_NEW_HOME_CHAT" :hint="PREFS_ASK_NEW_HOME_CHAT_DESCRIPTION">
            <ToggleSwitch data-test="bots-ask-new-home-chat" :model-value="form.confirm_new_home" :label="PREFS_ASK_NEW_HOME_CHAT" :disabled="!ready" @update:model-value="toggle('confirm_new_home', $event)" />
          </PreferenceRow>
          <PreferenceRow :label="PREFS_ASK_DELETE_AUTOMATION" :hint="PREFS_ASK_DELETE_AUTOMATION_HELP">
            <ToggleSwitch data-test="bots-ask-delete-automation" :model-value="form.confirm_delete_automation" :label="PREFS_ASK_DELETE_AUTOMATION" :disabled="!ready" @update:model-value="toggle('confirm_delete_automation', $event)" />
          </PreferenceRow>
        </template>
        <p v-if="error" data-test="bots-error" role="alert" :class="ERROR" class="pt-3">{{ error }}</p>
      </PreferenceSection>

      <PreferenceSection v-if="form.enabled" title="Seus bots" data-test="bots-list">
        <template #actions>
          <button type="button" data-test="bots-new" :class="BTN" @click="newBot.open($event.currentTarget as HTMLElement)"><IconPlus :size="14" />{{ SECTION_NEW_BOT }}</button>
        </template>
        <p v-if="store.bots.length === 0" data-test="bots-empty" class="m-0 py-4 text-sm text-fg-muted">{{ PREFS_EMPTY }}</p>
        <ul v-else class="m-0 flex list-none flex-col p-0">
          <li v-for="bot in store.bots" :key="bot.id" class="border-b border-line">
            <button
              type="button"
              data-test="bots-row"
              class="flex w-full cursor-pointer items-center gap-3 rounded-md border-0 bg-transparent px-1 py-2.5 text-left hover:bg-panel focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary"
              @click="openSettings(bot.id)"
            >
              <BotAvatar :bot="bot" :size="32" decorative />
              <span class="flex min-w-0 grow flex-col">
                <span class="truncate text-sm font-medium text-fg">{{ bot.name }}</span>
                <span v-if="bot.description" class="truncate text-[0.8125rem] text-fg-muted">{{ bot.description }}</span>
              </span>
              <span class="shrink-0 text-[0.8125rem] text-fg-muted">{{ bot.paused ? PREFS_STATE_PAUSED : PREFS_STATE_ACTIVE }}</span>
              <IconChevron :size="14" class="text-fg-subtle" />
            </button>
          </li>
        </ul>
      </PreferenceSection>
    </PreferencePage>
  </div>
</template>
