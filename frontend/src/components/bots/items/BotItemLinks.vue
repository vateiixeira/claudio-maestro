<script setup lang="ts">
import { computed, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { stopDispatch } from '../../../api/orchestration'
import { ApiError, errorMessage, openInEditor } from '../../../api/http'
import { automationsRoute } from '../../../automations/routes'
import { LINK_AUTOMATION_GONE } from '../../../automations/textsLinks'
import { type LinkView, automationLabel, linkView } from '../../../bots/itemLinks'
import { fill } from '../../../bots/texts'
import {
  DISPATCH_STATE_COMPLETED, DISPATCH_STATE_FAILED, DISPATCH_STATE_MISSING, DISPATCH_STATE_STOPPED, DISPATCH_STATE_UNKNOWN,
  DISPATCH_STATE_WORKING, DISPATCH_WORKER, ITEM_LINK_FILE_IS_FOLDER, ITEM_LINK_FILE_OUTSIDE, ITEM_VIEW_LINKS,
  ITEM_VIEW_MORE_LINKS_ONE, ITEM_VIEW_MORE_LINKS_OTHER, WORKER_STOP_NAMED,
} from '../../../bots/textsItems'
import { useNoticeStore } from '../../../stores/notice'
import type { BotItem, BotItemAutomationLink, BotItemDispatchLink, BotItemDispatchState } from '../../../types/api'
import AutomationCalendarIcon from '../../automations/AutomationCalendarIcon.vue'
import DisplayStateIcon from '../../DisplayStateIcon.vue'

// The links of an item as chips. The workers come first, as the "Conversas" tab draws them (the state, the name that opens its
// conversation, "Parar" while it works); then the other links: a URL by its domain, a PR by its number, a file by its name. A file
// opens in the editor only when it is inside a registered project, which the backend decides. An automation is its name with a
// calendar, ", pausada" when it is off, and opens the page of the automations on it; one that is gone is no link. Five chips,
// then "Mais N links".
const props = defineProps<{ item: BotItem }>()

const SHOWN = 5

type Entry =
  | { type: 'worker'; link: BotItemDispatchLink }
  | { type: 'plain'; view: LinkView }
  | { type: 'automation'; link: BotItemAutomationLink }

const entries = computed<Entry[]>(() => {
  const workers: Entry[] = []
  const others: Entry[] = []
  for (const link of props.item.links) {
    if (link.kind === 'dispatch') workers.push({ type: 'worker', link })
    else if (link.kind === 'automation') others.push({ type: 'automation', link })
    else others.push({ type: 'plain', view: linkView(link.kind, link.ref) })
  }
  return [...workers, ...others]
})

const all = ref(false)
const visible = computed(() => (all.value ? entries.value : entries.value.slice(0, SHOWN)))
const hidden = computed(() => entries.value.length - visible.value.length)

const STATE_NAMES: Record<BotItemDispatchState, string> = {
  working: DISPATCH_STATE_WORKING,
  completed: DISPATCH_STATE_COMPLETED,
  failed: DISPATCH_STATE_FAILED,
  stopped: DISPATCH_STATE_STOPPED,
  unknown: DISPATCH_STATE_UNKNOWN,
  missing: DISPATCH_STATE_MISSING,
}

const notice = useNoticeStore()

// A name that is null is an automation that was deleted; an empty one is an automation that was never named.
const automationName = (link: BotItemAutomationLink) => (link.name === null ? LINK_AUTOMATION_GONE : automationLabel(link.name, link.active))

const workerName = (link: BotItemDispatchLink) => link.title ?? DISPATCH_WORKER

// The worker that runs is the last one of the chain of follow-ups.
const stopping = ref<string | null>(null)
async function stop(link: BotItemDispatchLink) {
  const id = link.latest ?? link.ref
  if (stopping.value) return
  stopping.value = id
  try {
    await stopDispatch(id)
  } catch (e) {
    notice.show(errorMessage(e))
  } finally {
    stopping.value = null
  }
}

async function openFile(path: string) {
  if (/[\\/]$/.test(path)) {
    notice.show(fill(ITEM_LINK_FILE_IS_FOLDER, { path }))
    return
  }
  try {
    await openInEditor(path)
  } catch (e) {
    // The editor route refuses a path that is not inside a project with 403.
    notice.show(e instanceof ApiError && e.status === 403 ? fill(ITEM_LINK_FILE_OUTSIDE, { path }) : errorMessage(e))
  }
}

const CHIP = 'flex min-h-8 max-w-full items-center gap-1.5 rounded-lg border border-line px-2.5 text-[0.8125rem] text-fg pointer-coarse:min-h-11'
const FOCUS = 'focus-visible:outline-2 focus-visible:outline-primary'
</script>

<template>
  <ul v-if="entries.length" data-test="item-links" :aria-label="ITEM_VIEW_LINKS" class="m-0 flex list-none flex-wrap gap-2 p-0">
    <li v-for="(entry, index) in visible" :key="entry.type === 'worker' ? `w:${entry.link.ref}` : entry.type === 'automation' ? `a:${entry.link.ref}:${index}` : `${entry.view.kind}:${entry.view.ref}:${index}`" data-test="item-link" :class="CHIP">
      <template v-if="entry.type === 'worker'">
        <span data-test="worker-state" role="img" :aria-label="STATE_NAMES[entry.link.state]" class="flex shrink-0 items-center">
          <DisplayStateIcon v-if="entry.link.state === 'working'" display="running" :size="12" />
          <DisplayStateIcon v-else-if="entry.link.state === 'completed'" display="finished" :size="12" />
          <svg v-else width="12" height="12" viewBox="0 0 24 24" fill="none" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" :class="entry.link.state === 'failed' ? 'stroke-diff-del-fg' : 'stroke-fg-muted'">
            <template v-if="entry.link.state === 'failed'"><line x1="6" y1="6" x2="18" y2="18" /><line x1="18" y1="6" x2="6" y2="18" /></template>
            <rect v-else-if="entry.link.state === 'stopped'" x="6" y="6" width="12" height="12" rx="2" />
            <template v-else-if="entry.link.state === 'unknown'"><circle cx="12" cy="12" r="9" /><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .8-1 1.5M12 17v.01" /></template>
            <circle v-else cx="12" cy="12" r="9" stroke-dasharray="3 3.6" />
          </svg>
        </span>
        <RouterLink
          v-if="entry.link.sessionId"
          data-test="worker-open"
          :to="{ name: 'session', params: { id: entry.link.sessionId } }"
          :class="['min-w-0 truncate rounded text-fg no-underline hover:underline', FOCUS]"
        >{{ workerName(entry.link) }}</RouterLink>
        <span v-else data-test="worker-open" aria-disabled="true" class="min-w-0 truncate text-fg-muted">{{ workerName(entry.link) }}</span>
        <button
          v-if="entry.link.state === 'working'"
          type="button"
          data-test="worker-stop"
          :aria-label="fill(WORKER_STOP_NAMED, { name: workerName(entry.link) })"
          :title="fill(WORKER_STOP_NAMED, { name: workerName(entry.link) })"
          :disabled="stopping !== null"
          :class="['flex size-7 shrink-0 cursor-pointer pointer-coarse:size-11 items-center justify-center rounded border-0 bg-transparent p-0 text-fg-muted hover:bg-elevated hover:text-fg disabled:cursor-default disabled:opacity-60', FOCUS]"
          @click="stop(entry.link)"
        ><svg width="10" height="10" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><rect x="4" y="4" width="16" height="16" rx="2" /></svg></button>
      </template>
      <template v-else-if="entry.type === 'automation'">
        <AutomationCalendarIcon data-test="link-automation-icon" class="shrink-0 text-fg-muted" />
        <RouterLink
          v-if="entry.link.name !== null"
          data-test="link-automation"
          :to="automationsRoute({ automation: entry.link.ref })"
          :class="['min-w-0 truncate rounded text-info-soft no-underline hover:underline', FOCUS]"
        >{{ automationName(entry.link) }}</RouterLink>
        <span v-else data-test="link-automation-gone" class="min-w-0 truncate text-fg-muted">{{ automationName(entry.link) }}</span>
      </template>
      <a
        v-else-if="entry.view.href"
        :href="entry.view.href"
        target="_blank"
        rel="noopener noreferrer"
        :title="entry.view.ref"
        :class="['truncate rounded text-info-soft no-underline hover:underline', FOCUS]"
      >{{ entry.view.label }}</a>
      <button
        v-else-if="entry.view.kind === 'file'"
        type="button"
        data-test="link-file"
        :title="entry.view.ref"
        :class="['min-w-0 cursor-pointer truncate rounded border-0 bg-transparent p-0 text-left font-mono text-[0.8125rem] text-info-soft hover:underline', FOCUS]"
        @click="openFile(entry.view.ref)"
      >{{ entry.view.label }}</button>
      <span v-else :title="entry.view.ref" class="truncate">{{ entry.view.label }}</span>
    </li>
    <li v-if="hidden > 0" class="flex">
      <button
        type="button"
        data-test="links-more"
        :class="['min-h-8 cursor-pointer rounded-lg border border-dashed border-line-strong bg-transparent px-2.5 text-[0.8125rem] pointer-coarse:min-h-11 text-fg-muted hover:text-fg', FOCUS]"
        @click="all = true"
      >{{ fill(hidden === 1 ? ITEM_VIEW_MORE_LINKS_ONE : ITEM_VIEW_MORE_LINKS_OTHER, { count: hidden }) }}</button>
    </li>
  </ul>
</template>
