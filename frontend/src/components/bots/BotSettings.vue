<script setup lang="ts">
import { computed, inject, nextTick, reactive, ref, useId, watch } from 'vue'
import { routeLocationKey } from 'vue-router'
import { pauseBot, resumeBot, updateBot } from '../../api/bots'
import { errorMessage } from '../../api/http'
import { adoptBot, deleteBotAndForget } from '../../bots/botActions'
import { confirmLeave } from '../../bots/leaveGuard'
import { NO_PROJECT, projectMenuOptions } from '../../bots/projectOptions'
import { GITHUB } from '../../bots/textsGitHub'
import { fill } from '../../bots/texts'
import { NEW_CHAT_DEFAULT, NEW_MODEL_LABEL, NEW_PROJECT_NONE, NEW_REASONING_LABEL } from '../../bots/textsNew'
import { SETTINGS_EDIT_PICTURE } from '../../bots/textsPage'
import { SCHEDULE_GROUP } from '../../bots/textsRoutineSettings'
import {
  SETTINGS_ACTIVE, SETTINGS_AGENT_GROUP, SETTINGS_DELETE, SETTINGS_ITEMS_GROUP, SETTINGS_MEMORY, SETTINGS_MODEL,
  SETTINGS_MODEL_DESCRIPTION, SETTINGS_MUTE, SETTINGS_MUTE_DESCRIPTION, SETTINGS_NAME, SETTINGS_NOTIFICATIONS,
  SETTINGS_NOTIFY_COULD_NOT_FINISH, SETTINGS_NOTIFY_COULD_NOT_FINISH_DESCRIPTION, SETTINGS_NOTIFY_NEEDS_PERMISSION,
  SETTINGS_NOTIFY_NEEDS_PERMISSION_DESCRIPTION, SETTINGS_NOTIFY_TASK_COMPLETE, SETTINGS_NOTIFY_TASK_COMPLETE_DESCRIPTION,
  SETTINGS_PERMISSION_SAME, SETTINGS_PERMISSION_SAME_DESCRIPTION, SETTINGS_PERMISSIONS, SETTINGS_PERMISSIONS_DESCRIPTION,
  SETTINGS_PROJECT, SETTINGS_PROJECT_DESCRIPTION,
  SETTINGS_SKILLS, SETTINGS_SOUL, SETTINGS_SOUL_AND_MEMORY, SETTINGS_STALE_DAYS, SETTINGS_STALE_NEVER, SETTINGS_STALE_SHORT,
  SETTINGS_STALE_TITLE,
} from '../../bots/textsSettings'
import { ALL_EFFORTS, ALL_MODES, EFFORT_LABELS, MODE_LABELS } from '../../sessionOptions'
import { useBotRoutinesStore } from '../../stores/botRoutines'
import { useBotsStore } from '../../stores/bots'
import { useModelsStore } from '../../stores/models'
import { useProjectsStore } from '../../stores/projects'
import type { BotItemsStale, BotNotifications, BotUpdate, Effort, PermissionMode } from '../../types/api'
import OptionMenu, { type MenuOption } from '../session/OptionMenu.vue'
import BypassConfirmDialog from '../session/BypassConfirmDialog.vue'
import ToggleSwitch from '../ui/ToggleSwitch.vue'
import BotGitHub from './BotGitHub.vue'
import BotAvatar from './BotAvatar.vue'
import BotDeleteDialog from './BotDeleteDialog.vue'
import BotMemoryPanel from './BotMemoryPanel.vue'
import BotSkillsList from './BotSkillsList.vue'
import BotSoulEditor from './BotSoulEditor.vue'
import MascotPicker from './MascotPicker.vue'
import BotLookAroundSettings from './routines/BotLookAroundSettings.vue'
import BotTidyUpSettings from './routines/BotTidyUpSettings.vue'

// The settings of a bot, in the side panel of its page (`?panel=settings`) and in Preferences → Bots. Every field saves by itself, as
// in `OrchestrationPreferences`: the screen shows the value it asked for (`pending`) over the one the backend last confirmed (the bot in
// the store), only the key that changed goes in the request, and a refusal takes the value back and says why.
const props = defineProps<{ botId: string }>()
const emit = defineEmits<{ deleted: [] }>()

const NAME_MAX = 64
const NAME_ID = useId()
const SAME = 'same-as-chats'
const DEFAULT = 'chat-default'
const STALE: BotItemsStale[] = ['3', '5', '7', '14', 'never']
// "Planejamento" is a mode of the conversation, not a starting permission for the bot's sessions.
const MODES = ALL_MODES.filter((mode) => mode !== 'plan')

const store = useBotsStore()
const models = useModelsStore()
void models.ensureFor('claude')
const projects = useProjectsStore()
if (!projects.loaded) projects.load().catch(() => {})

const bot = computed(() => store.byId(props.botId))

// The routines (Look around and the memory upkeep) read the bot's Suggestions and tidy-up; the bot's own events keep them fresh after.
const routines = useBotRoutinesStore()
watch(() => props.botId, (id) => { void routines.loadBot(id) }, { immediate: true })

// `?section=` (from the rows of the routines, or from the review of a tidy-up) scrolls to a part of the settings and focuses its head.
// `memory-history` is the memory too, with its History open.
const SECTIONS = ['look-around', 'tidy-up', 'memory', 'memory-history']
const route = inject(routeLocationKey, null)
const root = ref<HTMLElement | null>(null)
const section = computed(() => {
  const value = route?.query.section
  return typeof value === 'string' && SECTIONS.includes(value) ? value : null
})

const openMemoryHistory = computed(() => section.value === 'memory-history')

watch([root, section], async ([element, name]) => {
  if (!element || !name) return
  await nextTick()
  const target = element.querySelector<HTMLElement>(`#${name === 'memory-history' ? 'memory' : name}`)
  target?.scrollIntoView?.({ block: 'start' })
  target?.querySelector<HTMLElement>('[data-section-head]')?.focus({ preventScroll: true })
}, { immediate: true, flush: 'post' })

// What the screen asked for and the backend has not answered yet.
type Pending = BotUpdate & { paused?: boolean }
const pending = reactive<Pending>({})
const error = ref<string | null>(null)

function shown<K extends keyof Pending>(key: K): NonNullable<typeof bot.value>[K & keyof NonNullable<typeof bot.value>] {
  return (key in pending ? pending[key] : bot.value?.[key as keyof NonNullable<typeof bot.value>]) as never
}

// Each key remembers the call that asked for its value last: an answer clears only what its own call asked for.
const lastCall: Partial<Record<keyof Pending, number>> = {}
let calls = 0

async function run(changes: Pending, request: () => Promise<Parameters<typeof adoptBot>[1]>): Promise<boolean> {
  error.value = null
  const call = ++calls
  Object.assign(pending, changes)
  for (const key of Object.keys(changes) as Array<keyof Pending>) lastCall[key] = call
  try {
    adoptBot(store, await request())
    return true
  } catch (failure) {
    error.value = errorMessage(failure)
    return false
  } finally {
    for (const key of Object.keys(changes) as Array<keyof Pending>) {
      // A newer choice for the same field keeps its own value.
      if (lastCall[key] === call) delete pending[key]
    }
  }
}

/** Saves the keys named, and only those. */
function save(changes: BotUpdate): Promise<boolean> {
  return run(changes, () => updateBot(props.botId, changes))
}

// --- Header: picture and name --------------------------------------------------------------------------

const pickingPicture = ref(false)
const nameText = ref(bot.value?.name ?? '')
const editingName = ref(false)
watch(() => bot.value?.name, (name) => {
  if (!editingName.value && name !== undefined) nameText.value = name
})

function pickPicture(next: { mascot: string; color: string }) {
  const current = bot.value
  if (!current) return
  const changes: BotUpdate = {}
  if (next.mascot !== (shown('mascot') as string)) changes.mascot = next.mascot
  if (next.color.toLowerCase() !== (shown('color') as string).toLowerCase()) changes.color = next.color
  if (Object.keys(changes).length) void save(changes)
}

// Enter and the blur that follows it are one confirmation.
let namingNow: string | null = null

async function commitName() {
  editingName.value = false
  const current = bot.value
  if (!current) return
  const name = nameText.value.trim()
  if (!name || name === current.name) {
    nameText.value = current.name
    return
  }
  if (name === namingNow) return
  namingNow = name
  const done = await save({ name })
  namingNow = null
  if (!done) nameText.value = bot.value?.name ?? current.name
}

function cancelName() {
  editingName.value = false
  nameText.value = bot.value?.name ?? ''
}

// --- Agent ---------------------------------------------------------------------------------------------

const projectOptions = computed(() => projectMenuOptions(projects.regular))
// An id the store does not know (not read yet, or a project that is gone) reads as no project.
const linkedProjectId = computed(() => (shown('linked_project_id') as number | null) ?? null)
const linkedProject = computed(() => projects.regular.find((entry) => entry.id === linkedProjectId.value))
// A project the store does not know marks nothing in the menu, so choosing "Nenhum" still clears it.
const selectedProject = computed(() => {
  if (linkedProjectId.value === null) return NO_PROJECT
  return linkedProject.value ? String(linkedProject.value.id) : null
})

function chooseProject(value: string) {
  void save({ linked_project_id: value === NO_PROJECT ? null : Number(value) })
}

const modelOptions = computed<MenuOption[]>(() => [
  { value: DEFAULT, label: NEW_CHAT_DEFAULT },
  ...models.modelsFor('claude')
    .filter((entry) => entry.value !== 'default')
    .map((entry) => ({ value: entry.value, label: entry.displayName, description: entry.description })),
])
const effortOptions: MenuOption[] = [
  { value: DEFAULT, label: NEW_CHAT_DEFAULT },
  ...ALL_EFFORTS.map((value) => ({ value, label: EFFORT_LABELS[value] })),
]
const model = computed(() => shown('model') as string | null)
const effort = computed(() => shown('effort') as Effort | null)
const modelText = computed(() => models.modelsFor('claude').find((entry) => entry.value === model.value)?.displayName ?? model.value ?? NEW_CHAT_DEFAULT)
const effortText = computed(() => (effort.value ? EFFORT_LABELS[effort.value] : NEW_CHAT_DEFAULT))

// --- Permissions ---------------------------------------------------------------------------------------

const permissionOptions: MenuOption[] = [
  { value: SAME, label: SETTINGS_PERMISSION_SAME, description: SETTINGS_PERMISSION_SAME_DESCRIPTION },
  ...MODES.map((mode) => ({ value: mode, label: MODE_LABELS[mode] })),
]
const permission = computed(() => shown('permission_mode') as PermissionMode | null)
const permissionText = computed(() => (permission.value ? MODE_LABELS[permission.value] ?? permission.value : SETTINGS_PERMISSION_SAME))
const confirmingBypass = ref(false)

function choosePermission(value: string) {
  if (value === (permission.value ?? SAME)) return
  if (value === SAME) void save({ permission_mode: null })
  else if (value === 'bypassPermissions') confirmingBypass.value = true
  else void save({ permission_mode: value as PermissionMode })
}

function confirmBypass() {
  confirmingBypass.value = false
  void save({ permission_mode: 'bypassPermissions' })
}

// --- Active, items -------------------------------------------------------------------------------------

const active = computed(() => !(shown('paused') as boolean))

function setActive(on: boolean) {
  void run({ paused: !on }, () => (on ? resumeBot(props.botId) : pauseBot(props.botId)))
}

const stale = computed(() => shown('items_stale') as BotItemsStale)
const staleLabel = (value: BotItemsStale) => (value === 'never' ? SETTINGS_STALE_NEVER : fill(SETTINGS_STALE_DAYS, { days: value }))

// --- Notifications -------------------------------------------------------------------------------------

const notifications = computed(() => shown('notifications') as BotNotifications)
const muted = computed(() => notifications.value.muted)

type Channel = Exclude<keyof BotNotifications, 'muted'>
const CHANNELS: Array<{ key: Channel; label: string; description: string }> = [
  { key: 'needsPermission', label: SETTINGS_NOTIFY_NEEDS_PERMISSION, description: SETTINGS_NOTIFY_NEEDS_PERMISSION_DESCRIPTION },
  { key: 'taskComplete', label: SETTINGS_NOTIFY_TASK_COMPLETE, description: SETTINGS_NOTIFY_TASK_COMPLETE_DESCRIPTION },
  { key: 'couldNotFinish', label: SETTINGS_NOTIFY_COULD_NOT_FINISH, description: SETTINGS_NOTIFY_COULD_NOT_FINISH_DESCRIPTION },
]

function setNotification(key: keyof BotNotifications, value: boolean) {
  void save({ notifications: { ...notifications.value, [key]: value } })
}

// --- Delete --------------------------------------------------------------------------------------------

const deleting = ref(false)

async function confirmDelete() {
  deleting.value = false
  const current = bot.value
  if (!current) return
  // A soul that waits for a choice would be lost with the bot's page: it asks first, as on any other way out.
  if (!(await confirmLeave())) return
  error.value = null
  try {
    await deleteBotAndForget(store, current)
    emit('deleted')
  } catch (failure) {
    error.value = errorMessage(failure)
  }
}

const group = 'm-0 flex h-7 items-center border-b border-line-strong font-mono text-xs tracking-[0.08em] text-fg-subtle uppercase'
const row = 'flex items-center gap-4 border-b border-line py-3'
</script>

<template>
  <div v-if="bot" ref="root" data-test="bot-settings" class="flex flex-col gap-6 px-4 py-4">
    <p v-if="error" data-test="settings-error" role="alert" class="m-0 rounded-lg border border-diff-del-fg/40 bg-diff-del-bg px-3.5 py-2.5 text-sm text-diff-del-fg">{{ error }}</p>

    <section class="flex flex-col gap-4">
      <div class="flex items-center gap-3">
        <button
          type="button"
          data-test="settings-picture"
          :aria-label="SETTINGS_EDIT_PICTURE"
          :title="SETTINGS_EDIT_PICTURE"
          :aria-expanded="pickingPicture"
          class="cursor-pointer rounded-[24%] border-0 bg-transparent p-0 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          @click="pickingPicture = !pickingPicture"
        ><BotAvatar :bot="{ mascot: shown('mascot') as string, color: shown('color') as string, name: bot.name }" :size="48" decorative /></button>
        <div class="flex min-w-0 grow flex-col gap-1">
          <label :for="NAME_ID" class="text-sm text-fg-muted">{{ SETTINGS_NAME }}</label>
          <input
            :id="NAME_ID"
            v-model="nameText"
            type="text"
            data-test="settings-name"
            autocomplete="off"
            :maxlength="NAME_MAX"
            class="h-9 w-full rounded-md border border-line-strong bg-elevated px-2.5 text-sm text-fg focus-visible:outline-2 focus-visible:outline-primary"
            @focus="editingName = true"
            @blur="commitName"
            @keydown.enter.prevent="commitName"
            @keydown.esc.prevent="cancelName"
          />
        </div>
      </div>
      <MascotPicker
        v-if="pickingPicture"
        :mascot="shown('mascot') as string"
        :color="shown('color') as string"
        @update="pickPicture"
      />
    </section>

    <section class="flex flex-col" :aria-labelledby="`${NAME_ID}-agent`">
      <h2 :id="`${NAME_ID}-agent`" :class="group">{{ SETTINGS_AGENT_GROUP }}</h2>
      <div :class="[row, 'flex-wrap']">
        <div class="min-w-48 flex-1">
          <div class="text-sm font-medium text-fg">{{ SETTINGS_PROJECT }}</div>
          <p class="m-0 text-xs text-fg-muted">{{ SETTINGS_PROJECT_DESCRIPTION }}</p>
        </div>
        <OptionMenu
          :name="SETTINGS_PROJECT"
          :text="linkedProject?.name ?? NEW_PROJECT_NONE"
          :options="projectOptions"
          :selected="selectedProject"
          @select="chooseProject"
        />
      </div>
      <div :class="[row, 'flex-wrap']">
        <div class="min-w-48 flex-1">
          <div class="text-sm font-medium text-fg">{{ SETTINGS_MODEL }}</div>
          <p class="m-0 text-xs text-fg-muted">{{ SETTINGS_MODEL_DESCRIPTION }}</p>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <OptionMenu
            :name="NEW_MODEL_LABEL"
            :prefix="`${NEW_MODEL_LABEL}:`"
            :text="modelText"
            :options="modelOptions"
            :selected="model ?? DEFAULT"
            @select="(value) => save({ model: value === DEFAULT ? null : value })"
          />
          <OptionMenu
            :name="NEW_REASONING_LABEL"
            :prefix="`${NEW_REASONING_LABEL}:`"
            :text="effortText"
            :options="effortOptions"
            :selected="effort ?? DEFAULT"
            @select="(value) => save({ effort: value === DEFAULT ? null : (value as Effort) })"
          />
        </div>
      </div>
      <div :class="[row, 'flex-wrap']">
        <div class="min-w-48 flex-1">
          <div class="text-sm font-medium text-fg">{{ SETTINGS_PERMISSIONS }}</div>
          <p class="m-0 text-xs text-fg-muted">{{ SETTINGS_PERMISSIONS_DESCRIPTION }}</p>
        </div>
        <OptionMenu
          :name="SETTINGS_PERMISSIONS"
          :text="permissionText"
          :options="permissionOptions"
          :selected="permission ?? SAME"
          @select="choosePermission"
        />
      </div>
      <div :class="row">
        <div class="flex-1 text-sm font-medium text-fg">{{ SETTINGS_ACTIVE }}</div>
        <ToggleSwitch data-test="settings-active" :model-value="active" :label="SETTINGS_ACTIVE" @update:model-value="setActive" />
      </div>
    </section>

    <section class="flex flex-col" :aria-labelledby="`${NAME_ID}-schedule`">
      <h2 :id="`${NAME_ID}-schedule`" :class="group">{{ SCHEDULE_GROUP }}</h2>
      <BotLookAroundSettings :bot-id="botId" />
      <BotTidyUpSettings :bot-id="botId" />
    </section>

    <section class="flex flex-col" :aria-labelledby="`${NAME_ID}-github`">
      <h2 :id="`${NAME_ID}-github`" :class="group">{{ GITHUB }}</h2>
      <BotGitHub :key="botId" :bot-id="botId" />
    </section>

    <section class="flex flex-col" :aria-labelledby="`${NAME_ID}-items`">
      <h2 :id="`${NAME_ID}-items`" :class="group">{{ SETTINGS_ITEMS_GROUP }}</h2>
      <div :class="[row, 'flex-wrap']">
        <div class="min-w-32 flex-1 text-sm font-medium text-fg">{{ SETTINGS_STALE_SHORT }}</div>
        <div role="group" :aria-label="SETTINGS_STALE_TITLE" class="inline-flex rounded-md border border-line-strong p-0.5">
          <button
            v-for="value in STALE"
            :key="value"
            type="button"
            :data-test="`settings-stale-${value}`"
            :aria-pressed="stale === value"
            class="h-7 cursor-pointer rounded border-0 px-2.5 text-sm font-medium focus-visible:outline-2 focus-visible:outline-primary"
            :class="stale === value ? 'bg-card text-fg' : 'bg-transparent text-fg-muted hover:text-fg'"
            @click="stale !== value && save({ items_stale: value })"
          >{{ staleLabel(value) }}</button>
        </div>
      </div>
    </section>

    <section class="flex flex-col gap-4" :aria-labelledby="`${NAME_ID}-soul`">
      <h2 :id="`${NAME_ID}-soul`" :class="group">{{ SETTINGS_SOUL_AND_MEMORY }}</h2>
      <div class="flex flex-col gap-2">
        <h3 class="m-0 text-sm font-semibold text-fg">{{ SETTINGS_SOUL }}</h3>
        <BotSoulEditor :bot-id="botId" />
      </div>
      <div id="memory" class="flex flex-col gap-2">
        <h3 tabindex="-1" data-section-head class="m-0 text-sm font-semibold text-fg focus-visible:outline-2 focus-visible:outline-primary">{{ SETTINGS_MEMORY }}</h3>
        <BotMemoryPanel :bot-id="botId" :open-history="openMemoryHistory" />
      </div>
    </section>

    <section class="flex flex-col gap-3" :aria-labelledby="`${NAME_ID}-skills`">
      <h2 :id="`${NAME_ID}-skills`" :class="group">{{ SETTINGS_SKILLS }}</h2>
      <BotSkillsList :bot-id="botId" />
    </section>

    <section class="flex flex-col" :aria-labelledby="`${NAME_ID}-notifications`">
      <h2 :id="`${NAME_ID}-notifications`" :class="group">{{ SETTINGS_NOTIFICATIONS }}</h2>
      <div :class="row">
        <div class="flex-1">
          <div class="text-sm font-medium text-fg">{{ SETTINGS_MUTE }}</div>
          <p class="m-0 text-xs text-fg-muted">{{ SETTINGS_MUTE_DESCRIPTION }}</p>
        </div>
        <ToggleSwitch data-test="settings-mute" :model-value="muted" :label="SETTINGS_MUTE" @update:model-value="setNotification('muted', $event)" />
      </div>
      <div v-for="channel in CHANNELS" :key="channel.key" :class="row">
        <div class="flex-1">
          <div class="text-sm font-medium text-fg">{{ channel.label }}</div>
          <p class="m-0 text-xs text-fg-muted">{{ channel.description }}</p>
        </div>
        <ToggleSwitch
          :data-test="`settings-notify-${channel.key}`"
          :model-value="!muted && notifications[channel.key]"
          :label="channel.label"
          :disabled="muted"
          @update:model-value="setNotification(channel.key, $event)"
        />
      </div>
    </section>

    <div>
      <button
        type="button"
        data-test="settings-delete"
        class="h-9 cursor-pointer rounded-lg border border-diff-del-fg/45 bg-transparent px-3.5 text-sm font-medium text-diff-del-fg hover:bg-diff-del-bg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
        @click="deleting = true"
      >{{ SETTINGS_DELETE }}</button>
    </div>

    <BotDeleteDialog v-if="deleting" :bot="bot" @confirm="confirmDelete" @cancel="deleting = false" />
    <BypassConfirmDialog v-if="confirmingBypass" @cancel="confirmingBypass = false" @confirm="confirmBypass" />
  </div>
</template>
