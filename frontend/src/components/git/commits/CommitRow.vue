<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import DiffLines from '../../conversation/DiffLines.vue'
import { GIT_ICON } from '../gitStyles'
import IconChevron from '../../icons/IconChevron.vue'
import IconArrowUp from '../../icons/IconArrowUp.vue'
import IconCopy from '../../icons/IconCopy.vue'
import { diffFromUnified } from '../../../conversation/diff'
import { errorMessage } from '../../../api/http'
import { formatActivity } from '../../../format'
import { useGitLogStore } from '../../../stores/gitLog'
import type { CommitDetail, CommitFile, FileDiff, LogCommit } from '../../../types/api'

const props = defineProps<{
  projectId: number
  repoPath: string
  commit: LogCommit
  /** Remote name shown on the commit the upstream points at ("origin"); null elsewhere. */
  upstreamLabel: string | null
  userEmail: string | null
}>()

const log = useGitLogStore()
const open = ref(false)
const detail = ref<CommitDetail | null>(null)
const error = ref<string | null>(null)
const openFile = ref<string | null>(null)
const diff = ref<FileDiff | null>(null)
const diffError = ref<string | null>(null)
const copied = ref<'hash' | 'message' | null>(null)
let detailGeneration = 0
let diffGeneration = 0

// Requests stay in the shared store cache; only the active selection may render them.
onBeforeUnmount(() => { detailGeneration++; diffGeneration++ })

const who = computed(() => (props.userEmail && props.commit.email === props.userEmail ? 'Você' : props.commit.author))
const when = computed(() => formatActivity(Date.parse(props.commit.date) / 1000))
const message = computed(() => (props.commit.body ? `${props.commit.subject}\n\n${props.commit.body}` : props.commit.subject))

async function toggle(): Promise<void> {
  const generation = ++detailGeneration
  open.value = !open.value
  if (!open.value) {
    diffGeneration++
    openFile.value = null
    diff.value = null
    diffError.value = null
  }
  if (!open.value || detail.value) return
  error.value = null
  try {
    const result = await log.commit(props.projectId, props.repoPath, props.commit.full_hash)
    if (generation === detailGeneration) detail.value = result
  } catch (e) {
    if (generation === detailGeneration) error.value = errorMessage(e)
  }
}

async function toggleFile(file: CommitFile): Promise<void> {
  const generation = ++diffGeneration
  if (openFile.value === file.path) { openFile.value = null; return }
  openFile.value = file.path
  diff.value = null
  diffError.value = null
  try {
    const result = await log.commitDiff(props.projectId, props.repoPath, props.commit.full_hash, file.path)
    if (generation === diffGeneration) diff.value = result
  } catch (e) {
    if (generation === diffGeneration) diffError.value = errorMessage(e)
  }
}

async function copy(kind: 'hash' | 'message'): Promise<void> {
  try {
    await navigator.clipboard.writeText(kind === 'hash' ? props.commit.full_hash : message.value)
    copied.value = kind
    setTimeout(() => { if (copied.value === kind) copied.value = null }, 1500)
  } catch {
    copied.value = null
  }
}

const folder = (path: string) => (path.includes('/') ? path.slice(0, path.lastIndexOf('/')) : '')
const base = (path: string) => path.slice(path.lastIndexOf('/') + 1)
const LETTER_CLASS: Record<string, string> = { M: 'text-fg-muted', A: 'text-diff-add-fg', C: 'text-diff-add-fg', D: 'text-diff-del-fg', R: 'text-info-soft' }
</script>

<template>
  <li data-test="commit-row" class="flex flex-col">
    <div class="group flex min-h-7 min-w-0 items-center gap-1.5 rounded-md px-1 hover:bg-card pointer-coarse:min-h-11" :class="{ 'bg-card': open }">
      <button
        type="button"
        data-test="commit-toggle"
        :aria-expanded="open"
        :title="commit.full_hash"
        class="flex min-w-0 grow cursor-pointer items-center gap-1.5 self-stretch rounded py-1 text-left focus-visible:outline-2 focus-visible:outline-primary @xl:py-0"
        @click="toggle"
      >
        <IconChevron :open="open" :size="12" class="text-fg-subtle" />
        <span v-if="commit.pushed === false" data-test="commit-unpushed" class="flex shrink-0 text-fg" role="img" aria-label="Ainda não enviado" title="Ainda não enviado"><IconArrowUp :size="12" /></span>
        <span v-else aria-hidden="true" class="mx-[3px] size-1.5 shrink-0 rounded-full bg-fg-subtle" />
        <span v-if="upstreamLabel" data-test="upstream-tag" class="shrink-0 rounded-full border border-info-soft px-2 text-xs leading-[1.125rem] text-info-soft">{{ upstreamLabel }}</span>
        <!-- Narrow, who and when go below the subject, which is what the person looks for. -->
        <span class="flex min-w-0 grow flex-col @xl:flex-row @xl:items-center @xl:gap-3">
          <span class="min-w-0 truncate text-[0.8125rem] text-fg @xl:grow">{{ commit.subject }}</span>
          <span class="min-w-0 truncate text-xs text-fg-subtle @xl:max-w-[32%] @xl:shrink-0" :title="`${who}, ${when}`">{{ who }}, {{ when }}</span>
        </span>
      </button>
      <!-- On a touch screen the two buttons come with the open commit: beside every title they would leave no room for it. -->
      <span class="flex shrink-0 items-center opacity-0 group-focus-within:opacity-100 group-hover:opacity-100 pointer-coarse:opacity-100" :class="{ 'pointer-coarse:hidden': !open }">
        <button type="button" data-test="copy-hash" :class="GIT_ICON" :aria-label="copied === 'hash' ? 'Hash copiado' : 'Copiar hash'" :title="copied === 'hash' ? 'Copiado' : 'Copiar hash'" @click="copy('hash')"><IconCopy :size="14" /></button>
        <button type="button" data-test="copy-message" :class="GIT_ICON" :aria-label="copied === 'message' ? 'Mensagem copiada' : 'Copiar mensagem'" title="Copiar mensagem" @click="copy('message')"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h10" /></svg></button>
      </span>
    </div>

    <div v-if="open" data-test="commit-detail" class="my-1 ml-2 flex min-w-0 flex-col gap-2 border-l border-line-strong py-1 pl-3 @xl:ml-[1.125rem]">
      <p v-if="error" role="alert" class="m-0 text-[0.8125rem] text-diff-del-fg">{{ error }}</p>
      <template v-else>
        <p class="m-0 flex flex-wrap gap-x-3 text-xs break-all text-fg-subtle">
          <span class="font-mono select-all">{{ commit.full_hash }}</span>
          <span>{{ commit.author }} &lt;{{ commit.email }}&gt;</span>
          <span>{{ new Date(commit.date).toLocaleString('pt-BR') }}</span>
        </p>
        <p v-if="commit.body" class="m-0 break-words text-[0.8125rem] whitespace-pre-wrap text-fg">{{ commit.body }}</p>
        <p v-if="!detail" class="m-0 text-xs text-fg-muted">Carregando…</p>
        <ul v-else class="m-0 flex list-none flex-col p-0">
          <li v-for="file in detail.files" :key="file.path" data-test="commit-file" class="flex flex-col">
            <button type="button" :aria-expanded="openFile === file.path" class="flex min-h-7 w-full cursor-pointer items-center gap-2 rounded-md px-1 text-left hover:bg-card focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:min-h-11" :title="file.old_path ? `${file.path} (antes ${file.old_path})` : file.path" @click="toggleFile(file)">
              <span class="min-w-0 grow truncate"><span class="text-[0.8125rem] text-fg">{{ base(file.path) }}</span><span class="ml-2 font-mono text-xs text-fg-subtle">{{ folder(file.path) }}</span></span>
              <span v-if="file.added != null" class="text-xs text-diff-add-fg tabular-nums">+{{ file.added }}</span>
              <span v-if="file.removed != null" class="text-xs text-diff-del-fg tabular-nums">−{{ file.removed }}</span>
              <span data-test="file-letter" class="w-3 text-center text-xs font-semibold" :class="LETTER_CLASS[file.status]">{{ file.status }}</span>
            </button>
            <div v-if="openFile === file.path" class="py-1">
              <p v-if="diffError" role="alert" class="m-0 text-xs text-diff-del-fg">{{ diffError }}</p>
              <p v-else-if="!diff" class="m-0 text-xs text-fg-muted">Carregando…</p>
              <template v-else>
                <p v-if="diff.notice" class="m-0 text-xs text-fg-muted">{{ diff.notice }}</p>
                <DiffLines :lines="diffFromUnified(diff.diff)" />
                <p v-if="diff.truncated" class="m-0 text-xs text-fg-muted">Diff cortado: o arquivo é grande demais.</p>
              </template>
            </div>
          </li>
        </ul>
        <p v-if="detail?.files_truncated" class="m-0 text-xs text-fg-muted">O commit tem mais arquivos do que a lista mostra.</p>
      </template>
    </div>
  </li>
</template>
