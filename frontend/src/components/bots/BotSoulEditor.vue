<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { getSoul, putSoul } from '../../api/bots'
import { ApiError, errorMessage, openInEditor } from '../../api/http'
import { registerLeaveGuard } from '../../bots/leaveGuard'
import { fill } from '../../bots/texts'
import {
  SOUL_DOUBLE_CLICK_HINT, SOUL_EDIT, SOUL_EMPTY, SOUL_FILE_CHANGED_ON_DISK, SOUL_KEEP_MINE, SOUL_OPEN_AS_FILE, SOUL_READ,
  SOUL_READING, SOUL_SAVED, SOUL_SAVING, SOUL_STATS, SOUL_UNSAVED, SOUL_USE_THEIRS, SOUL_VIEW,
} from '../../bots/textsSoul'
import { renderMarkdown } from '../../conversation/markdown'
import { useBotsStore } from '../../stores/bots'
import SoulLeaveDialog from './SoulLeaveDialog.vue'

// The SOUL.md of a bot, to read as markdown or to edit. It saves when the field loses focus and when the component closes, from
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
const html = computed(() => renderMarkdown(draft.value))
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

function showRead() {
  mode.value = 'read'
  void save()
}

async function showEdit() {
  mode.value = 'edit'
  await nextTick()
  area.value?.focus()
}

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
  void save()
})
</script>

<template>
  <section data-test="soul-editor" class="flex flex-col gap-3">
    <p v-if="!loaded && !error" data-test="soul-loading" class="m-0 text-sm text-fg-muted">{{ fill(SOUL_READING, { file: SOUL_FILE }) }}</p>
    <template v-else-if="loaded">
      <div class="flex flex-wrap items-center gap-2">
        <div role="group" :aria-label="SOUL_VIEW" class="inline-flex rounded-md border border-line-strong p-0.5">
          <button
            type="button"
            data-test="soul-mode-read"
            :aria-pressed="mode === 'read'"
            class="h-7 cursor-pointer rounded border-0 px-2.5 text-sm font-medium focus-visible:outline-2 focus-visible:outline-primary"
            :class="mode === 'read' ? 'bg-card text-fg' : 'bg-transparent text-fg-muted hover:text-fg'"
            @click="showRead"
          >{{ SOUL_READ }}</button>
          <button
            type="button"
            data-test="soul-mode-edit"
            :aria-pressed="mode === 'edit'"
            class="h-7 cursor-pointer rounded border-0 px-2.5 text-sm font-medium focus-visible:outline-2 focus-visible:outline-primary"
            :class="mode === 'edit' ? 'bg-card text-fg' : 'bg-transparent text-fg-muted hover:text-fg'"
            @click="showEdit"
          >{{ SOUL_EDIT }}</button>
        </div>
        <span data-test="soul-status" role="status" class="text-xs text-fg-muted">{{ status }}</span>
        <button
          v-if="filePath"
          type="button"
          data-test="soul-open-file"
          class="ml-auto h-7 cursor-pointer rounded-md border border-line-strong bg-transparent px-2.5 text-xs font-medium text-fg hover:bg-card focus-visible:outline-2 focus-visible:outline-primary"
          @click="openFile"
        >{{ SOUL_OPEN_AS_FILE }}</button>
      </div>

      <div
        v-if="conflict"
        data-test="soul-conflict"
        role="alert"
        class="flex flex-col gap-2 rounded-lg border border-line-strong bg-card p-3 text-sm text-fg"
      >
        <p class="m-0">{{ fill(SOUL_FILE_CHANGED_ON_DISK, { file: SOUL_FILE }) }}</p>
        <div class="flex flex-wrap gap-2">
          <button
            type="button"
            data-test="soul-use-theirs"
            class="h-8 cursor-pointer rounded-lg border border-line-strong bg-transparent px-3 text-sm font-medium text-fg hover:bg-bg focus-visible:outline-2 focus-visible:outline-primary"
            @click="useTheirs"
          >{{ SOUL_USE_THEIRS }}</button>
          <button
            type="button"
            data-test="soul-keep-mine"
            class="h-8 cursor-pointer rounded-lg border-0 bg-primary px-3 text-sm font-semibold text-primary-fg hover:bg-primary-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
            @click="keepMine"
          >{{ SOUL_KEEP_MINE }}</button>
        </div>
      </div>

      <textarea
        v-if="mode === 'edit'"
        ref="area"
        v-model="draft"
        data-test="soul-textarea"
        :aria-label="SOUL_EDIT"
        spellcheck="false"
        rows="14"
        class="min-h-48 w-full resize-y rounded-md border border-line-strong bg-bg p-2.5 font-mono text-sm leading-relaxed text-fg focus-visible:outline-2 focus-visible:outline-primary"
        @blur="save"
      />
      <template v-else>
        <!-- Safe: markdown-it runs with `html: false`, so raw HTML in the soul is escaped. -->
        <div
          v-if="draft.trim()"
          data-test="soul-read"
          :title="SOUL_DOUBLE_CLICK_HINT"
          class="markdown rounded-md text-sm leading-[1.6]"
          @dblclick="showEdit"
          v-html="html"
        />
        <p v-else data-test="soul-empty" :title="SOUL_DOUBLE_CLICK_HINT" class="m-0 text-sm text-fg-muted" @dblclick="showEdit">{{ SOUL_EMPTY }}</p>
      </template>
      <span data-test="soul-stats" class="text-xs text-fg-subtle">{{ stats }}</span>
    </template>
    <SoulLeaveDialog
      v-if="leaving"
      :file="SOUL_FILE"
      @mine="answer('mine')"
      @theirs="answer('theirs')"
      @stay="answer('stay')"
    />
    <p v-if="error" data-test="soul-error" role="alert" class="m-0 text-sm text-diff-del-fg">{{ error }}</p>
  </section>
</template>
