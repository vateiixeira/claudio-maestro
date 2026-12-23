<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import ScmDiffModal from './ScmDiffModal.vue'
import ScmFileRow from './ScmFileRow.vue'
import IconChevron from '../../icons/IconChevron.vue'
import { GIT_FOLD, GIT_ICON, GIT_ICON_DANGER } from '../gitStyles'
import IconPlus from '../../icons/IconPlus.vue'
import type { ChangedFile, ChangesGroup, RepoDetails, RepoFile } from '../../../types/api'

const props = defineProps<{
  projectId: number
  repo: RepoDetails
  /** `staged`, `changes`, `conflict` or `ready` (merge). */
  group: string
  title: string
  files: RepoFile[]
  revision: number
  readOnly: boolean
  disabled: boolean
  /** Names of the two branches in the conflict markers of the diff. */
  conflictLabels?: { ours: string; theirs: string } | null
}>()
const emit = defineEmits<{
  stage: [paths: string[]]; unstage: [paths: string[]]; discard: [files: RepoFile[]]; editor: [file: RepoFile]
}>()

const open = ref(true)
const selectedKey = ref<string | null>(null)
const opener = shallowRef<HTMLElement | null>(null)
const groupToggle = ref<HTMLButtonElement | null>(null)
const keyOf = (f: RepoFile) => `${f.status}:${f.path}`
const selected = computed(() => props.files.find(file => keyOf(file) === selectedKey.value) ?? null)
watch(selected, file => { if (!file) selectedKey.value = null })
// Two sources, not one list: a list made in the getter is always new, and every reread of the state would close the diff.
watch([() => props.projectId, () => props.repo.path], () => { selectedKey.value = null })
function openDiff(file: RepoFile, trigger: HTMLElement) {
  opener.value = trigger
  selectedKey.value = keyOf(file)
}

const diffGroup = computed<ChangesGroup>(() => ({
  path: props.repo.path, rel_path: props.repo.rel_path, branch: props.repo.branch,
  detached: props.repo.detached, head: props.repo.head, files: [],
}))
const changedFile = (f: RepoFile): ChangedFile => ({
  path: `${props.repo.path}/${f.path}`, rel_path: f.path, added: f.added, removed: f.removed, uncommitted: true,
  diff_scope: f.status === 'staged' ? 'staged' : f.status === 'conflict' ? 'combined' : 'unstaged',
})
const paths = computed(() => [...new Set(props.files.map((f) => f.path))])
</script>

<template>
  <div data-test="scm-group" :data-group="group" class="flex flex-col">
    <div class="group flex min-h-8 items-center gap-1.5 rounded-md pr-1 hover:bg-card focus-within:bg-card pointer-coarse:pr-0">
      <button ref="groupToggle" type="button" data-test="scm-group-toggle" :aria-expanded="open" :class="GIT_FOLD" class="grow pl-1" @click="open = !open">
        <IconChevron :open="open" :size="12" class="text-fg-subtle" />
        <span data-test="scm-group-title" class="font-semibold text-fg"><slot name="title">{{ title }}</slot></span>
        <span data-test="scm-group-count" class="text-xs tabular-nums text-fg-subtle">{{ paths.length }}</span>
      </button>
      <span v-if="!readOnly" class="flex shrink-0 items-center opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 pointer-coarse:opacity-100">
        <!-- A provided slot may render nothing (no actions at all); only an absent one gets the defaults. -->
        <slot v-if="$slots['group-actions']" name="group-actions" />
        <template v-else>
          <button v-if="group !== 'staged'" type="button" data-test="group-discard-all" :class="GIT_ICON_DANGER" :disabled="disabled" aria-label="Descartar todas" title="Descartar todas" @click="emit('discard', files)">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 12a9 9 0 1 0 3-6.7L3 8" /><path d="M3 3v5h5" /></svg>
          </button>
          <button v-if="group === 'staged'" type="button" data-test="group-unstage-all" :class="GIT_ICON" :disabled="disabled" aria-label="Tirar todas da preparação" title="Tirar todas da preparação" @click="emit('unstage', paths)">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><line x1="5" y1="12" x2="19" y2="12" /></svg>
          </button>
          <button v-else type="button" data-test="group-stage-all" :class="GIT_ICON" :disabled="disabled" aria-label="Preparar todas" title="Preparar todas" @click="emit('stage', paths)">
            <IconPlus />
          </button>
        </template>
      </span>
    </div>
    <slot v-if="open" name="note" />
    <ul v-if="open" class="m-0 flex list-none flex-col p-0">
      <li v-for="f in files" :key="keyOf(f)" class="flex flex-col">
        <ScmFileRow
          :file="f"
          :open="selectedKey === keyOf(f)"
          :read-only="readOnly"
          :disabled="disabled"
          @toggle="openDiff(f, $event)"
          @editor="emit('editor', f)"
          @discard="emit('discard', [f])"
          @stage="emit('stage', [f.path])"
          @unstage="emit('unstage', [f.path])"
        >
          <template v-if="$slots['file-actions']" #actions><slot name="file-actions" :file="f" /></template>
        </ScmFileRow>
      </li>
    </ul>
    <ScmDiffModal v-if="selected" :project-id="projectId" :group="diffGroup" :file="changedFile(selected)" :revision="revision" :conflict-labels="conflictLabels" :return-focus="opener" :fallback-focus="groupToggle" @close="selectedKey = null" />
  </div>
</template>
