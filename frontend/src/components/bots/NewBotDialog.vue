<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId } from 'vue'
import { isNavigationFailure, useRouter } from 'vue-router'
import { createBot } from '../../api/bots'
import { COLORS, PICKABLE_MASCOTS } from '../../bots/mascots'
import { NO_PROJECT, projectMenuOptions } from '../../bots/projectOptions'
import { botRoute } from '../../bots/routes'
import {
  ERR_GENERIC, NEW_CANCEL, NEW_CHAT_DEFAULT, NEW_CREATE, NEW_IDENTITY_COUNTER, NEW_IDENTITY_LABEL,
  NEW_IDENTITY_PLACEHOLDER, NEW_IDENTITY_TOO_LONG, NEW_MODEL_LABEL, NEW_NAME_LABEL, NEW_NAME_PLACEHOLDER, NEW_OPEN_FAILED,
  NEW_PROJECT_HINT, NEW_PROJECT_LABEL, NEW_PROJECT_NONE, NEW_REASONING_LABEL, NEW_SUBMIT_HINT, NEW_TITLE, NEW_USE_DEFAULTS,
  NEW_USING_CHAT_DEFAULT,
} from '../../bots/textsNew'
import { fill } from '../../bots/texts'
import { ALL_EFFORTS, EFFORT_LABELS } from '../../sessionOptions'
import { useBotsStore } from '../../stores/bots'
import { useModelsStore } from '../../stores/models'
import { useNewBotStore } from '../../stores/newBot'
import { useProjectsStore } from '../../stores/projects'
import type { Effort, Project } from '../../types/api'
import OptionMenu, { type MenuOption } from '../session/OptionMenu.vue'
import BotAvatar from './BotAvatar.vue'
import MascotPicker from './MascotPicker.vue'

// "Novo bot": the picture is drawn when the dialog opens, then the name, the project (or none), the identity and, if the person
// wants, the model and the reasoning. An empty name is fine (the backend gives "Novo bot"). A refusal shows in the dialog and keeps every field.

const IDENTITY_MAX = 1000
// The limit of the name in the backend (`NAME_MAX_LENGTH`).
const NAME_MAX = 64
// The counter only shows when the limit is near.
const COUNTER_FROM = 800
const DEFAULT = 'chat-default'

const store = useNewBotStore()
const bots = useBotsStore()
const models = useModelsStore()
const projects = useProjectsStore()
const router = useRouter()

const titleId = useId()
const counterId = useId()
const nameId = useId()
const identityId = useId()

const panel = ref<HTMLElement | null>(null)
const nameInput = ref<HTMLInputElement | null>(null)
// Where the focus goes back when the dialog closes: the element that asked for it (`open(opener)`), if it is still in the
// document (a menu item is gone by then), else the one that had the focus when the dialog opened.
const requestedOpener = store.opener
const focusedOpener = document.activeElement instanceof HTMLElement ? document.activeElement : null

const pick = <T,>(list: readonly T[]): T => list[Math.min(list.length - 1, Math.floor(Math.random() * list.length))] as T
const picture = ref({ mascot: pick(PICKABLE_MASCOTS), color: pick(COLORS) })
const name = ref('')
// The project as it was when chosen, not only its id: if it is removed while the dialog is open, the field still says which one
// was asked for, the backend refuses it and the person can pick another or none.
const project = ref<Project | null>(null)
const identity = ref('')
const useDefaults = ref(true)
const model = ref<string | null>(null)
const effort = ref<Effort | null>(null)

const error = ref<string | null>(null)
const submitting = ref(false)
// Once the bot exists a second "Criar" would make another one.
const created = ref(false)

// The backend strips the identity before it checks the limit and counts code points, so the count is of the stripped text in code points.
const identityLength = computed(() => [...identity.value.trim()].length)
const tooLong = computed(() => identityLength.value > IDENTITY_MAX)
const showCounter = computed(() => identityLength.value >= COUNTER_FROM)
const counterText = computed(() => fill(tooLong.value ? NEW_IDENTITY_TOO_LONG : NEW_IDENTITY_COUNTER, { count: identityLength.value, max: IDENTITY_MAX }))
const canSubmit = computed(() => !submitting.value && !created.value && !tooLong.value)

if (!projects.loaded) projects.load().catch(() => {})
const projectOptions = computed(() => projectMenuOptions(projects.regular))

function chooseProject(value: string): void {
  project.value = projects.regular.find((entry) => String(entry.id) === value) ?? null
  error.value = null
}

void models.ensureFor('claude')
const modelOptions = computed<MenuOption[]>(() => [
  { value: DEFAULT, label: NEW_CHAT_DEFAULT },
  ...models.modelsFor('claude')
    .filter((entry) => entry.value !== 'default')
    .map((entry) => ({ value: entry.value, label: entry.displayName, description: entry.description })),
])
const modelText = computed(() => models.modelsFor('claude').find((entry) => entry.value === model.value)?.displayName ?? model.value ?? NEW_CHAT_DEFAULT)
const effortOptions = computed<MenuOption[]>(() => [
  { value: DEFAULT, label: NEW_CHAT_DEFAULT },
  ...ALL_EFFORTS.map((value) => ({ value, label: EFFORT_LABELS[value] })),
])
const effortText = computed(() => (effort.value ? EFFORT_LABELS[effort.value] : NEW_CHAT_DEFAULT))

function close(): void {
  if (submitting.value) return
  store.close()
}

function reason(failure: unknown): string {
  return failure instanceof Error && failure.message ? failure.message : ERR_GENERIC
}

async function submit(): Promise<void> {
  if (!canSubmit.value) return
  submitting.value = true
  error.value = null
  let id: string
  let botName: string
  try {
    const bot = await createBot({
      name: name.value.trim() || null,
      identity: identity.value.trim() || null,
      mascot: picture.value.mascot,
      color: picture.value.color,
      model: useDefaults.value ? null : model.value,
      effort: useDefaults.value ? null : effort.value,
      linked_project_id: project.value?.id ?? null,
    })
    id = bot.id
    botName = bot.name
  } catch (failure) {
    error.value = reason(failure)
    submitting.value = false
    return
  }
  created.value = true
  // The socket also announces it; this makes the new bot show at once.
  bots.reload().catch(() => {})
  let opened = false
  try {
    opened = !isNavigationFailure(await router.push(botRoute(id)))
  } catch {
    opened = false
  }
  submitting.value = false
  if (opened) store.close()
  else error.value = fill(NEW_OPEN_FAILED, { name: botName })
}

// The pointer must go down and up on the backdrop: a drag that ends there (a text selection) does not cancel.
let downOnBackdrop = false
function onBackdropDown(event: MouseEvent): void {
  downOnBackdrop = event.target === event.currentTarget
}
function onBackdropClick(event: MouseEvent): void {
  if (event.target === event.currentTarget && downOnBackdrop) close()
  downOnBackdrop = false
}

const TABBABLE = 'button:not([disabled]):not([tabindex="-1"]), input:not([disabled]):not([tabindex="-1"]), textarea:not([disabled]):not([tabindex="-1"]), [tabindex]:not([tabindex="-1"]):not(button):not(input):not(textarea)'

// On the document, not on the panel: a click on the text sends the focus to the body, and Esc and Tab must still work.
// A menu of the model or of the reasoning lives in <body>: it handles its own Esc and Tab.
function onDocumentKey(event: KeyboardEvent): void {
  if ((event.target as Element | null)?.closest?.('[role="menu"]')) return
  if (event.key === 'Escape') {
    event.preventDefault()
    close()
    return
  }
  if (event.key !== 'Tab' || !panel.value) return
  const items = [...panel.value.querySelectorAll<HTMLElement>(TABBABLE)]
  const first = items[0]
  const last = items[items.length - 1]
  if (!first || !last) return
  const active = document.activeElement
  if (!panel.value.contains(active)) {
    event.preventDefault()
    ;(event.shiftKey ? last : first).focus()
  } else if (event.shiftKey && active === first) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && active === last) {
    event.preventDefault()
    first.focus()
  }
}

// Ctrl+Enter (or Cmd+Enter) creates from anywhere in the dialog; Enter alone creates from the name and breaks the line in the identity.
function onPanelKey(event: KeyboardEvent): void {
  if (event.key !== 'Enter' || event.isComposing || event.keyCode === 229) return
  const target = event.target as HTMLElement
  if (event.ctrlKey || event.metaKey) {
    event.preventDefault()
    void submit()
  } else if (target === nameInput.value) {
    event.preventDefault()
    void submit()
  }
}

onMounted(async () => {
  document.addEventListener('keydown', onDocumentKey)
  await nextTick()
  nameInput.value?.focus()
})
onBeforeUnmount(() => {
  document.removeEventListener('keydown', onDocumentKey)
  const target = requestedOpener?.isConnected ? requestedOpener : focusedOpener
  target?.focus()
})
</script>

<template>
  <div
    data-test="new-bot-backdrop"
    class="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
    @mousedown="onBackdropDown"
    @click="onBackdropClick"
  >
    <section
      ref="panel"
      role="dialog"
      aria-modal="true"
      :aria-labelledby="titleId"
      data-test="new-bot-dialog"
      class="flex max-h-full w-full max-w-[480px] flex-col rounded-2xl border border-line-strong bg-panel shadow-2xl"
      @keydown="onPanelKey"
    >
      <h2 :id="titleId" class="m-0 px-5 pt-4 pb-2 text-lg font-semibold tracking-[-0.015em]">{{ NEW_TITLE }}</h2>
      <div class="flex min-h-0 grow flex-col gap-4 overflow-y-auto px-5 py-3">
        <div class="flex items-end gap-3">
          <BotAvatar :bot="{ mascot: picture.mascot, color: picture.color, name: '' }" :size="48" />
          <div class="flex min-w-0 grow flex-col gap-1">
            <label :for="nameId" class="text-sm text-fg-muted">{{ NEW_NAME_LABEL }}</label>
            <input
              :id="nameId"
              ref="nameInput"
              v-model="name"
              type="text"
              data-test="new-bot-name"
              :placeholder="NEW_NAME_PLACEHOLDER"
              autocomplete="off"
              :maxlength="NAME_MAX"
              class="h-9 w-full rounded-md border border-line-strong bg-elevated px-2.5 text-sm text-fg placeholder:text-fg-subtle focus-visible:outline-2 focus-visible:outline-primary"
              @input="error = null"
            />
          </div>
        </div>

        <div class="flex flex-col gap-1" data-test="new-bot-project">
          <span class="text-sm text-fg-muted">{{ NEW_PROJECT_LABEL }}</span>
          <OptionMenu
            class="w-fit max-w-full"
            :name="NEW_PROJECT_LABEL"
            :text="project?.name ?? NEW_PROJECT_NONE"
            :options="projectOptions"
            :selected="project ? String(project.id) : NO_PROJECT"
            @select="chooseProject"
          />
          <p class="m-0 text-xs text-fg-subtle">{{ NEW_PROJECT_HINT }}</p>
        </div>

        <MascotPicker :mascot="picture.mascot" :color="picture.color" @update="picture = $event" />

        <div class="flex flex-col gap-1">
          <label :for="identityId" class="text-sm text-fg-muted">{{ NEW_IDENTITY_LABEL }}</label>
          <textarea
            :id="identityId"
            v-model="identity"
            data-test="new-bot-identity"
            rows="4"
            :placeholder="NEW_IDENTITY_PLACEHOLDER"
            :aria-describedby="showCounter ? counterId : undefined"
            :aria-invalid="tooLong"
            class="w-full resize-y rounded-md border bg-elevated px-2.5 py-2 text-sm text-fg placeholder:text-fg-subtle focus-visible:outline-2 focus-visible:outline-primary"
            :class="tooLong ? 'border-diff-del-fg' : 'border-line-strong'"
            @input="error = null"
          />
          <span
            v-if="showCounter"
            :id="counterId"
            data-test="new-bot-counter"
            aria-live="polite"
            class="self-end text-xs tabular-nums"
            :class="tooLong ? 'font-semibold text-diff-del-fg' : 'text-fg-subtle'"
          >{{ counterText }}</span>
        </div>

        <div class="flex flex-col gap-2">
          <label class="flex w-fit cursor-pointer items-center gap-2 text-sm text-fg">
            <input v-model="useDefaults" type="checkbox" data-test="new-bot-defaults" class="size-4 cursor-pointer accent-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary" />
            {{ NEW_USE_DEFAULTS }}
          </label>
          <p v-if="useDefaults" class="m-0 text-xs text-fg-subtle">{{ NEW_USING_CHAT_DEFAULT }}</p>
          <div v-else class="flex flex-wrap items-center gap-2">
            <OptionMenu
              :name="NEW_MODEL_LABEL"
              :prefix="`${NEW_MODEL_LABEL}:`"
              :text="modelText"
              :options="modelOptions"
              :selected="model ?? DEFAULT"
              @select="(value) => (model = value === DEFAULT ? null : value)"
            />
            <OptionMenu
              :name="NEW_REASONING_LABEL"
              :prefix="`${NEW_REASONING_LABEL}:`"
              :text="effortText"
              :options="effortOptions"
              :selected="effort ?? DEFAULT"
              @select="(value) => (effort = value === DEFAULT ? null : (value as Effort))"
            />
          </div>
        </div>

        <p v-if="error" data-test="new-bot-error" role="alert" class="m-0 text-sm text-diff-del-fg">{{ error }}</p>
      </div>
      <div class="flex items-center gap-2 px-5 pt-2 pb-4">
        <span class="grow text-xs text-fg-subtle">{{ NEW_SUBMIT_HINT }}</span>
        <button
          type="button"
          data-test="new-bot-cancel"
          :disabled="submitting"
          class="h-9 cursor-pointer rounded-lg border border-line-strong px-3.5 text-sm font-medium text-fg hover:bg-card focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-50"
          @click="close"
        >{{ NEW_CANCEL }}</button>
        <button
          type="button"
          data-test="new-bot-create"
          :disabled="!canSubmit"
          class="h-9 cursor-pointer rounded-lg border-0 bg-primary px-3.5 text-sm font-semibold text-primary-fg hover:bg-primary-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-50"
          @click="submit"
        >{{ NEW_CREATE }}</button>
      </div>
    </section>
  </div>
</template>
