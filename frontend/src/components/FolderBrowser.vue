<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { errorMessage, listDirs } from '../api/http'
import { tildePath } from '../format'
import BranchLabel from './git/BranchLabel.vue'
import { dirBranchText } from '../stores/git'
import type { DirEntry, DirListing } from '../types/api'

defineProps<{ selected: string | null }>()

const emit = defineEmits<{
  /** A folder was picked. `display` is the path with `~` for the home folder. */
  select: [folder: { name: string; path: string; display: string; git: boolean; branch: string | null; detached: boolean }]
  /** The home folder, known after the first listing. */
  home: [path: string]
}>()

const listing = ref<DirListing | null>(null)
const home = ref<string | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)

// "~" plus one crumb per folder below home.
const crumbs = computed(() => {
  const current = listing.value
  if (!current || !home.value) return []
  const base = home.value
  const parts = current.path === base ? [] : current.path.slice(base.length + 1).split('/')
  return [
    { label: '~', path: base },
    ...parts.map((part, index) => ({ label: part, path: `${base}/${parts.slice(0, index + 1).join('/')}` })),
  ]
})

// Each load takes a number; only the newest one may show its answer.
let generation = 0

async function load(path?: string): Promise<void> {
  const mine = ++generation
  loading.value = true
  error.value = null
  try {
    const result = await listDirs(path)
    if (mine !== generation) return
    if (path === undefined) {
      home.value = result.path
      emit('home', result.path)
    }
    listing.value = result
  } catch (e) {
    if (mine === generation) error.value = errorMessage(e)
  } finally {
    if (mine === generation) loading.value = false
  }
}

function select(entry: DirEntry): void {
  emit('select', {
    name: entry.name,
    path: entry.path,
    display: tildePath(entry.path, home.value),
    git: entry.git,
    branch: entry.branch ?? null,
    detached: entry.detached === true,
  })
}

async function enter(entry: DirEntry): Promise<void> {
  select(entry)
  await load(entry.path)
}

onMounted(() => load())
</script>

<template>
  <div class="flex min-w-0 flex-col gap-2">
    <div class="flex min-w-0 items-center gap-1 text-[0.8125rem]">
      <button
        type="button"
        data-test="dir-up"
        class="flex size-9 shrink-0 cursor-pointer items-center justify-center rounded-lg border-0 bg-transparent text-fg-muted hover:bg-card hover:text-fg focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-40 disabled:hover:bg-transparent pointer-coarse:size-11"
        aria-label="Pasta de cima"
        title="Pasta de cima"
        :disabled="!listing?.parent || loading"
        @click="listing?.parent && load(listing.parent)"
      >
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M12 19V5M5 12l7-7 7 7" />
        </svg>
      </button>
      <nav aria-label="Caminho da pasta" class="flex min-w-0 flex-wrap items-center gap-0.5 font-mono">
        <template v-for="(crumb, index) in crumbs" :key="crumb.path">
          <span v-if="index > 0" class="text-fg-subtle" aria-hidden="true">/</span>
          <button
            type="button"
            data-test="crumb"
            class="h-9 cursor-pointer rounded-lg border-0 bg-transparent px-2 hover:bg-card focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:h-11"
            :class="index === crumbs.length - 1 ? 'text-fg' : 'text-fg-muted'"
            :aria-current="index === crumbs.length - 1 ? 'location' : undefined"
            @click="load(crumb.path)"
          >
            {{ crumb.label }}
          </button>
        </template>
      </nav>
    </div>

    <p v-if="error" class="m-0 text-sm text-diff-del-fg" role="alert">
      {{ error }}
    </p>

    <div
      v-else
      data-test="dir-list"
      class="scroll-thin flex max-h-[22rem] min-h-11 flex-col overflow-y-auto border-y border-line"
      :aria-busy="loading"
      :class="{ 'is-stale': loading && listing }"
    >
      <p v-if="listing && listing.entries.length === 0" class="m-0 py-3 text-sm text-fg-muted">
        Nenhuma pasta dentro desta.
      </p>
      <div v-for="entry in listing?.entries ?? []" :key="entry.path" class="flex shrink-0 items-stretch border-b border-line last:border-b-0" :class="selected === entry.path ? 'bg-card' : 'hover:bg-panel'">
        <button
          type="button"
          data-test="dir"
          class="flex min-h-11 min-w-0 flex-1 cursor-pointer items-center gap-2.5 border-0 bg-transparent px-2.5 text-left text-sm text-fg focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary"
          :class="{ 'font-semibold': selected === entry.path }"
          :aria-pressed="selected === entry.path"
          @click="select(entry)"
          @dblclick="enter(entry)"
          @keydown.enter.prevent="enter(entry)"
        >
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" class="shrink-0" :class="selected === entry.path ? 'stroke-primary' : 'stroke-fg-subtle'" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />
          </svg>
          <span data-test="dir-name" class="min-w-0 flex-1 truncate">{{ entry.name }}</span>
          <BranchLabel
            v-if="entry.git && entry.branch"
            data-test="dir-branch"
            :text="dirBranchText(entry.branch, entry.detached === true)"
            muted
            class="max-w-[45%] font-normal"
          />
          <span v-else-if="entry.git" class="text-xs font-normal text-fg-subtle">git</span>
        </button>
        <!-- A double click says nothing on a phone: the way in is a button of its own. -->
        <button
          type="button"
          data-test="dir-enter"
          :aria-label="`Ver as pastas de ${entry.name}`"
          :title="`Ver as pastas de ${entry.name}`"
          class="grid w-11 shrink-0 cursor-pointer place-items-center border-0 bg-transparent text-fg-subtle hover:text-fg focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary"
          @click="enter(entry)"
        >
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6" /></svg>
        </button>
      </div>
    </div>
  </div>
</template>
