<script setup lang="ts">
import { computed, useId } from 'vue'
import { safeHttpUrl } from '../../../conversation/tool'
import { suggestionLinkLabel } from '../../../bots/suggestionLink'
import { fill } from '../../../bots/texts'
import { DISMISS, DISMISS_NAMED, START, START_NAMED, SUGGESTION_UNSEEN } from '../../../bots/textsSuggestions'
import type { Suggestion } from '../../../types/botRoutines'
import IconGithub from '../../icons/IconGithub.vue'

// One suggestion of the Look around: where it came from, its title, a dot while it is new and the two things to do with it. The
// row opens the suggestion's link in another tab (when it has one); "Começar" and "Dispensar" are the parent's to answer.
const props = defineProps<{ suggestion: Suggestion; unseen: boolean; busy: boolean }>()
defineEmits<{ start: []; dismiss: [] }>()

const link = computed(() => (props.suggestion.link ? safeHttpUrl(props.suggestion.link) : null))
const linkLabel = computed(() => (link.value ? suggestionLinkLabel(link.value) : ''))
const description = computed(() => [props.suggestion.why, linkLabel.value].filter(Boolean).join(' · '))
const descriptionId = `suggestion-why-${useId()}`
</script>

<template>
  <li
    data-test="suggestion-row"
    :data-suggestion-id="suggestion.id"
    class="group flex min-h-8 items-center gap-1 rounded-md hover:bg-card"
  >
    <component
      :is="link ? 'a' : 'div'"
      v-bind="link ? { href: link, target: '_blank', rel: 'noopener noreferrer', 'aria-describedby': descriptionId } : {}"
      :title="description"
      class="flex min-w-0 grow items-center gap-1.5 rounded-md px-1.5 py-1 text-sm text-fg no-underline"
      :class="link ? 'cursor-pointer focus-visible:outline-2 focus-visible:outline-primary' : ''"
    >
      <IconGithub v-if="suggestion.source === 'github'" data-test="suggestion-github" :size="14" class="text-fg-muted" />
      <span v-else data-test="suggestion-source-gap" class="inline-block size-3.5 shrink-0" aria-hidden="true" />
      <span data-test="suggestion-title" class="min-w-0 truncate">{{ suggestion.title }}</span>
      <span v-if="unseen" data-test="suggestion-unseen" class="size-1.5 shrink-0 rounded-full bg-primary"><span class="sr-only">{{ SUGGESTION_UNSEEN }}</span></span>
      <span v-if="link" :id="descriptionId" class="sr-only">{{ description }}</span>
    </component>
    <button
      type="button"
      data-test="suggestion-start"
      :disabled="busy"
      :aria-label="fill(START_NAMED, { title: suggestion.title })"
      class="h-6 shrink-0 cursor-pointer rounded-md border border-line-strong bg-transparent px-2 text-xs font-medium text-fg hover:bg-elevated focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-50"
      @click="$emit('start')"
    >{{ START }}</button>
    <button
      type="button"
      data-test="suggestion-dismiss"
      :disabled="busy"
      :aria-label="fill(DISMISS_NAMED, { title: suggestion.title })"
      :title="DISMISS"
      class="inline-flex size-6 shrink-0 cursor-pointer items-center justify-center rounded-md border-0 bg-transparent p-0 text-fg-subtle hover:bg-elevated hover:text-fg focus-visible:outline-2 focus-visible:outline-primary disabled:cursor-default disabled:opacity-50"
      @click="$emit('dismiss')"
    >
      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12" /></svg>
    </button>
  </li>
</template>
