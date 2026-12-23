<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { getSoul, putSoul } from '../../api/bots'
import { ApiError, errorMessage, openInEditor } from '../../api/http'
import { registerLeaveGuard } from '../../bots/leaveGuard'
import { fill } from '../../bots/texts'
import {
  SOUL_DOUBLE_CLICK_HINT, SOUL_EDIT, SOUL_EMPTY, SOUL_FILE_CHANGED_ON_DISK, SOUL_KEEP_MINE, SOUL_OPEN_AS_FILE, SOUL_READ,
  SOUL_READING, SOUL_SAVED, SOUL_SAVING, SOUL_STATS, SOUL_UNSAVED, SOUL_USE_THEIRS, SOUL_VIEW,
  SOUL_PART_LEAVE, SOUL_PART_LEAVE_DESCRIPTION, SOUL_PART_LEAVE_OK,
} from '../../bots/textsSoul'
import { useBotsStore } from '../../stores/bots'
import ConfirmDialog from '../ConfirmDialog.vue'
import { BTN, BTN_PRIMARY, BTN_QUIET, ERROR } from '../ui/buttonStyles'
import TextParts from '../ui/TextParts.vue'
import SoulLeaveDialog from './SoulLeaveDialog.vue'

// The SOUL.md of a bot. Reading shows it by parts, and each part is edited and saved alone; "Editar tudo" opens the whole file in
// one field, which saves when it loses focus and when the component closes. Both save from
// the version it read (`base_version`): if the file changed on the disk meanwhile, the backend refuses with `soul_conflict` and the
// person chooses between the disk's text and their own. Nothing is written over the disk while that choice is open.
const props = defineProps<{ botId: string }>()

const SOUL_FILE = 'SOUL.md'

interface Disk { text: string; version: string }

const store = useBotsStore()

const loaded = ref(false)
const mode = ref<'read' | 'edit'>('read')
const draft = ref('')
// What the file holds as far as this screen knows, and the version of it to send back when saving.
const savedText = ref('')
const version = ref('')
const saving = ref(false)
const conflict = ref<Disk | null>(null)
const error = ref<string | null>(null)
const area = ref<HTMLTextAreaElement | null>(null)

const dirty = computed(() => draft.value !== savedText.value)
const status = computed(() => (saving.value ? SOUL_SAVING : dirty.value ? SOUL_UNSAVED : SOUL_SAVED))
const stats = computed(() => {
  const text = draft.value
  return fill(SOUL_STATS, {
    lines: text ? text.split('\n').length : 0,
    words: text.split(/\s+/).filter(Boolean).length,
  })
})
const filePath = computed(() => {
  const home = store.byId(props.botId)?.home
  if (!home) return null
  const separator = home.includes('\\') && !home.includes('/') ? '\\' : '/'
  return `${home.replace(/[\\/]+$/, '')}${separator}${SOUL_FILE}`
})

onMounted(async () => {
  try {
    const soul = await getSoul(props.botId)
    draft.value = savedText.value = soul.text
    version.value = soul.version
    // An empty soul opens in edition, as in the Orca; `SOUL_EMPTY` is what the reading says when it is still empty.
    if (!soul.text.trim()) mode.value = 'edit'
    loaded.value = true
  } catch (e) {
    error.value = errorMessage(e)
  }
})

// Saves one after the other, so a blur during a save waits for it and then sends what is still unsaved.
let chain: Promise<void> = Promise.resolve()

function queue(job: () => Promise<void>): Promise<void> {
  chain = chain.then(job)
  return chain
}

async function write(base: string) {
  const text = draft.value
  saving.value = true
  error.value = null
  try {
    const saved = await putSoul(props.botId, text, base)
    savedText.value = saved.text
    version.value = saved.version
    conflict.value = null
  } catch (e) {
    const disk = e instanceof ApiError && e.status === 409 && e.data?.code === 'soul_conflict' ? e.data.disk : null
    if (disk && typeof disk === 'object') {
      const { text: diskText, version: diskVersion } = disk as Record<string, unknown>
      conflict.value = { text: String(diskText ?? ''), version: String(diskVersion ?? '') }
    } else {
      error.value = errorMessage(e)
    }
  } finally {
    saving.value = false
  }
}

function save(): Promise<void> {
  return queue(async () => {
    if (!loaded.value || conflict.value || !dirty.value) return
    await write(version.value)
  })
}

/**
 * Saves the text with one part changed. A conflict is not a failure of the part: its text stays in the draft, on the screen, and the
 * box of the conflict asks which one wins. Any other refusal takes the draft back and leaves the part open with what was written.
 */
async function savePart(text: string): Promise<void> {
  const before = draft.value
  error.value = null
  draft.value = text
  await save()
  if (!error.value) return
  const message = error.value
  error.value = null
  draft.value = before
  throw new Error(message)
}

function useTheirs() {
  const disk = conflict.value
  if (!disk) return
  draft.value = savedText.value = disk.text
  version.value = disk.version
  conflict.value = null
  error.value = null
}

function keepMine(): Promise<void> {
  return queue(async () => {
    const disk = conflict.value
    if (disk) await write(disk.version)
  })
}

// --- A part being edited ------------------------------------------------------------------------------
// It has its own "Salvar trecho", so what was written in it is only in its field until then: leaving it asks first.
const editingPart = ref(false)
const partDirty = ref(false)
const leavingPart = ref(false)
let choosePart: ((leave: boolean) => void) | null = null

const partChanged = () => editingPart.value && partDirty.value

function confirmPart(): Promise<boolean> {
  if (!partChanged()) return Promise.resolve(true)
  choosePart?.(false)
  leavingPart.value = true
  return new Promise((resolve) => { choosePart = resolve })
}

function answerPart(leave: boolean) {
  const resolve = choosePart
  choosePart = null
  leavingPart.value = false
  resolve?.(leave)
}

function onReadDoubleClick(event: MouseEvent) {
  // A double click on a control, or on the field of a part (it selects a word), is not a request to edit everything.
  if (event.target instanceof Element && event.target.closest('button, input, textarea')) return
  void showEdit()
}

function showRead() {
  mode.value = 'read'
  void save()
}

async function showEdit() {
  if (partChanged() && !(await confirmPart())) return
  editingPart.value = false
  mode.value = 'edit'
  await nextTick()
  area.value?.focus()
}

const MODES = [
  { mode: 'read', label: SOUL_READ, show: showRead },
  { mode: 'edit', label: SOUL_EDIT, show: showEdit },
] as const

async function openFile() {
  if (!filePath.value) return
  error.value = null
  try {
    await openInEditor(filePath.value)
  } catch (e) {
    error.value = errorMessage(e)
  }
}

// --- Leaving with the conflict open -------------------------------------------------------------------
// The settings ask before closing (`confirmLeave`): the edit that waits for a choice would be lost. "Manter a minha" writes it over
// the disk and leaves, "Usar a do disco" takes the disk's text and leaves, and dismissing stays.
type LeaveChoice = 'mine' | 'theirs' | 'stay' | 'gone'

const leaving = ref(false)
let choose: ((choice: LeaveChoice) => void) | null = null
let asking: Promise<boolean> | null = null

function ask(): Promise<LeaveChoice> {
  leaving.value = true
  return new Promise((resolve) => {
    choose = resolve
  })
}

function answer(choice: LeaveChoice) {
  const resolve = choose
  choose = null
  leaving.value = false
  resolve?.(choice)
}

async function confirmLeaving(): Promise<boolean> {
  if (!(await confirmPart())) return false
  // The blur of the click that leaves starts a save that may still be on its way: wait for it (and for what it leaves unsaved),
  // because a 409 only shows up when it ends, and the edit has to be asked about then, not lost with the component.
  await save()
  if (!conflict.value) return true
  // Two asks at once (a click and the route) share one dialog and its answer.
  asking ??= (async () => {
    const choice = await ask()
    if (choice === 'stay') return false
    if (choice === 'theirs') {
      useTheirs()
      return true
    }
    if (choice === 'mine') {
      await keepMine()
      return conflict.value === null && !error.value
    }
    return true
  })().finally(() => { asking = null })
  return asking
}

const unregister = registerLeaveGuard(confirmLeaving)

onBeforeUnmount(() => {
  unregister()
  answer('gone')
  answerPart(true)
  void save()
})
</script>

<template>
  <section data-test="soul-editor" class="flex flex-col gap-3">
    <p v-if="!loaded && !error" data-test="soul-loading" class="m-0 text-sm text-fg-muted">{{ fill(SOUL_READING, { file: SOUL_FILE }) }}</p>
    <template v-else-if="loaded">
      <div class="flex flex-wrap items-center gap-x-3 gap-y-2">
        <div role="group" :aria-label="SOUL_VIEW" class="inline-flex rounded-lg border border-line-strong p-0.5">
          <button
            v-for="option in MODES"
            :key="option.mode"
            type="button"
            :data-test="`soul-mode-${option.mode}`"
            :aria-pressed="mode === option.mode"
            class="h-8 cursor-pointer rounded-md border-0 px-3 text-sm font-medium focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:h-10"
            :class="mode === option.mode ? 'bg-card text-fg' : 'bg-transparent text-fg-muted hover:text-fg'"
            @click="option.show"
          >{{ option.label }}</button>
        </div>
        <span data-test="soul-status" role="status" class="text-[0.8125rem]" :class="dirty && !saving ? 'text-fg' : 'text-fg-muted'">{{ status }}</span>
        <button v-if="filePath" type="button" data-test="soul-open-file" class="ml-auto" :class="BTN_QUIET" @click="openFile">{{ SOUL_OPEN_AS_FILE }}</button>
      </div>

      <div
        v-if="conflict"
        data-test="soul-conflict"
        role="alert"
        class="flex flex-col gap-3 rounded-xl border border-warning-soft/50 bg-panel p-4 text-sm text-fg"
      >
        <p class="m-0">{{ fill(SOUL_FILE_CHANGED_ON_DISK, { file: SOUL_FILE }) }}</p>
        <div class="flex flex-wrap gap-2">
          <button type="button" data-test="soul-use-theirs" :class="BTN" @click="useTheirs">{{ SOUL_USE_THEIRS }}</button>
          <button type="button" data-test="soul-keep-mine" :class="BTN_PRIMARY" @click="keepMine">{{ SOUL_KEEP_MINE }}</button>
        </div>
      </div>

      <textarea
        v-if="mode === 'edit'"
        ref="area"
        v-model="draft"
        data-test="soul-textarea"
        :aria-label="SOUL_EDIT"
        spellcheck="false"
        class="field field-grow resize-y font-mono text-[0.8125rem] leading-relaxed"
        style="--rows: 14; --max-rows: 32"
        @blur="save"
      />
      <template v-else>
        <div v-if="draft.trim()" data-test="soul-read" :title="editingPart ? undefined : SOUL_DOUBLE_CLICK_HINT" @dblclick="onReadDoubleClick">
          <!-- While the conflict is open there is nothing to edit: the text may be about to change. -->
          <TextParts :text="draft" :save="conflict ? undefined : savePart" @editing="editingPart = $event" @dirty="partDirty = $event" />
        </div>
        <p v-else data-test="soul-empty" :title="SOUL_DOUBLE_CLICK_HINT" class="m-0 text-sm text-fg-muted" @dblclick="showEdit">{{ SOUL_EMPTY }}</p>
      </template>
      <span data-test="soul-stats" class="text-xs text-fg-subtle tabular-nums">{{ stats }}</span>
    </template>
    <SoulLeaveDialog
      v-if="leaving"
      :file="SOUL_FILE"
      @mine="answer('mine')"
      @theirs="answer('theirs')"
      @stay="answer('stay')"
    />
    <ConfirmDialog v-if="leavingPart" data-test="soul-part-leave" tone="danger" :title="SOUL_PART_LEAVE" :confirm-label="SOUL_PART_LEAVE_OK" @confirm="answerPart(true)" @cancel="answerPart(false)">
      <p class="m-0 text-sm text-fg-muted">{{ SOUL_PART_LEAVE_DESCRIPTION }}</p>
    </ConfirmDialog>
    <p v-if="error" data-test="soul-error" role="alert" :class="ERROR">{{ error }}</p>
  </section>
</template>
