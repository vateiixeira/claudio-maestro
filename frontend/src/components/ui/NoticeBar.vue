<script setup lang="ts">
import { onBeforeUnmount, watch } from 'vue'
import { NOTICE_DISMISS } from '../../bots/textsPage'
import { useNoticeStore } from '../../stores/notice'

// The notice a page leaves for the person when it sends them somewhere else (`useNoticeStore`). It stays for 8 seconds,
// and the person can close it before. The region is always on the page and is the status itself: a screen reader reads the
// text when it appears.
const notice = useNoticeStore()
const SHOWN_MS = 8000
let timer: ReturnType<typeof setTimeout> | null = null

// Watching the count, not the text: the same notice shown again restarts the time.
watch(() => notice.shownCount, () => {
  if (timer) clearTimeout(timer)
  timer = setTimeout(() => notice.clear(), SHOWN_MS)
})
onBeforeUnmount(() => { if (timer) clearTimeout(timer) })
</script>

<template>
  <div role="status" class="pointer-events-none notice-region fixed inset-x-0 bottom-6 z-[70] flex justify-center px-4">
    <div
      v-if="notice.message"
      data-test="notice-bar"
      class="animate-enter pointer-events-auto flex max-w-[520px] items-center gap-3 rounded-lg border border-line-strong bg-elevated py-2 pr-2 pl-3.5 text-sm text-fg shadow-lg"
    >
      <span data-test="notice-text" class="min-w-0">{{ notice.message }}</span>
      <button
        v-if="notice.action"
        type="button"
        data-test="notice-action"
        class="h-8 shrink-0 cursor-pointer rounded-md border-0 bg-transparent px-2.5 text-sm font-semibold text-primary underline decoration-line-strong underline-offset-4 hover:bg-card hover:decoration-primary focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:h-11"
        @click="notice.runAction()"
      >{{ notice.action.label }}</button>
      <button
        type="button"
        data-test="notice-dismiss"
        :aria-label="NOTICE_DISMISS"
        :title="NOTICE_DISMISS"
        class="flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-md border-0 bg-transparent p-0 text-fg-muted hover:bg-elevated hover:text-fg focus-visible:outline-2 focus-visible:outline-primary"
        @click="notice.clear()"
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><line x1="6" y1="6" x2="18" y2="18" /><line x1="18" y1="6" x2="6" y2="18" /></svg>
      </button>
    </div>
  </div>
</template>

<style scoped>
/* Above the bar of the phone, and above what the person is typing. */
@media (max-width: 1023px) { .notice-region { bottom: calc(5rem + env(safe-area-inset-bottom)); } }
</style>
