<script setup lang="ts">
import { computed } from 'vue'
import { fill } from '../../bots/texts'
import {
  FIRST_AGENT, FIRST_FAILED, FIRST_LOOK_READ, FIRST_LOOK_READING, FIRST_NAMES_MORE, FIRST_PROJECTS_NONE, FIRST_PROJECTS_ONE,
  FIRST_PROJECTS_OTHER, FIRST_PROJECTS_READING, FIRST_STEP_CREATE, FIRST_STEP_REPLY, FIRST_STEP_START, FIRST_SUBTITLE,
  FIRST_WORKSPACES_NONE, FIRST_WORKSPACES_ONE, FIRST_WORKSPACES_OTHER,
} from '../../bots/textsChat'
import { useProjectsStore } from '../../stores/projects'
import { useSessionsStore } from '../../stores/sessions'
import type { Bot } from '../../types/api'
import BotAvatar from './BotAvatar.vue'

// What a new bot's chat shows until the bot answers for the first time: who it is, the three steps of its setup and what it
// looks at in the Maestro (only what the screen already knows: the registered projects and the worktrees of open conversations).
const props = defineProps<{
  bot: Pick<Bot, 'name' | 'mascot' | 'color'>
  /** The kickoff was sent: the agent is started and the bot is working on its first message. */
  started: boolean
  /** The setup did not finish. */
  failed?: boolean
}>()

const projects = useProjectsStore()
const sessions = useSessionsStore()

const NAMES_SHOWN = 3

const projectsText = computed(() => {
  if (!projects.loaded) return FIRST_PROJECTS_READING
  const names = projects.regular.map((project) => project.name)
  if (names.length === 0) return FIRST_PROJECTS_NONE
  const shown = names.slice(0, NAMES_SHOWN).join(', ')
  const list = names.length > NAMES_SHOWN ? fill(FIRST_NAMES_MORE, { names: shown, count: names.length - NAMES_SHOWN }) : shown
  return names.length === 1 ? fill(FIRST_PROJECTS_ONE, { names: list }) : fill(FIRST_PROJECTS_OTHER, { count: names.length, names: list })
})

// A workspace is a linked worktree some open conversation (not a bot's) works in.
const workspaces = computed(() => new Set(sessions.all.filter((s) => !s.bot && !s.finished && s.worktree_path).map((s) => s.worktree_path)).size)
const workspacesText = computed(() => {
  if (workspaces.value === 0) return FIRST_WORKSPACES_NONE
  return workspaces.value === 1 ? FIRST_WORKSPACES_ONE : fill(FIRST_WORKSPACES_OTHER, { count: workspaces.value })
})

type StepState = 'done' | 'doing' | 'todo'
const steps = computed<{ label: string; state: StepState }[]>(() => [
  { label: FIRST_STEP_CREATE, state: 'done' },
  { label: fill(FIRST_STEP_START, { agent: FIRST_AGENT }), state: props.started ? 'done' : 'doing' },
  { label: FIRST_STEP_REPLY, state: props.started ? 'doing' : 'todo' },
])
</script>

<template>
  <section data-test="bot-first-screen" class="flex flex-col items-center gap-6 px-4 py-10 text-center">
    <div class="flex flex-col items-center gap-3">
      <span data-test="first-screen-avatar" class="inline-flex motion-safe:animate-pulse">
        <BotAvatar :bot="bot" :size="96" />
      </span>
      <h2 data-test="first-screen-name" class="m-0 text-lg font-semibold text-fg">{{ bot.name }}</h2>
      <p data-test="first-screen-subtitle" class="m-0 text-sm text-fg-muted">{{ fill(FIRST_SUBTITLE, { agent: FIRST_AGENT }) }}</p>
    </div>
    <p v-if="failed" role="alert" class="m-0 rounded-md border border-diff-del-fg/40 bg-diff-del-bg px-3 py-2 text-sm text-diff-del-fg">{{ FIRST_FAILED }}</p>
    <ol class="m-0 flex w-full max-w-sm list-none flex-col gap-2 rounded-xl border border-line bg-card/60 p-3 text-left">
      <li
        v-for="step in steps"
        :key="step.label"
        data-test="first-step"
        :data-state="step.state"
        :aria-current="step.state === 'doing' ? 'step' : undefined"
        class="flex items-center gap-2.5 text-sm"
        :class="step.state === 'todo' ? 'text-fg-subtle' : 'text-fg'"
      >
        <svg
          v-if="step.state === 'done'"
          data-shape="check"
          width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"
          class="shrink-0 text-primary" aria-hidden="true"
        ><path d="M20 6 9 17l-5-5" /></svg>
        <svg
          v-else-if="step.state === 'doing'"
          data-shape="spinner"
          width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round"
          class="shrink-0 text-primary motion-safe:animate-spin" aria-hidden="true"
        ><path d="M12 3a9 9 0 1 1-9 9" /></svg>
        <svg
          v-else
          data-shape="circle"
          width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
          class="shrink-0" aria-hidden="true"
        ><circle cx="12" cy="12" r="8" /></svg>
        <span>{{ step.label }}</span>
      </li>
    </ol>
    <div class="flex w-full max-w-sm flex-col gap-1.5 text-left text-xs text-fg-muted">
      <h3 data-test="first-look-title" class="m-0 text-xs font-medium text-fg">{{ projects.loaded ? FIRST_LOOK_READ : FIRST_LOOK_READING }}</h3>
      <p data-test="first-look-projects" class="m-0">{{ projectsText }}</p>
      <p data-test="first-look-workspaces" class="m-0">{{ workspacesText }}</p>
    </div>
  </section>
</template>
