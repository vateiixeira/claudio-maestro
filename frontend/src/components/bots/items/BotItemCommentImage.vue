<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { fetchCommentImage } from '../../../api/botItems'
import { ITEM_ACTIVITY_IMAGE_ALT, ITEM_ACTIVITY_IMAGE_FAILED } from '../../../bots/textsItemsView'

// One image of a comment. The route needs `X-Maestro`, so the bytes come by `fetch` as a blob and the page shows an object URL,
// which is revoked when the image goes away. The same component can be handed another image (the page stepped to another item,
// whose event ids repeat: `e5` is in every item): it reads the new one and lets the old one go.
const props = defineProps<{ uid: string; eventId: string; index: number }>()

const url = ref<string | null>(null)
const failed = ref(false)
let controller: AbortController | null = null

function release() {
  controller?.abort()
  controller = null
  if (url.value) URL.revokeObjectURL(url.value)
  url.value = null
}

async function read() {
  release()
  failed.value = false
  const mine = new AbortController()
  controller = mine
  try {
    const blob = await fetchCommentImage(props.uid, props.eventId, props.index, mine.signal)
    if (mine.signal.aborted) return
    url.value = URL.createObjectURL(blob)
  } catch {
    if (!mine.signal.aborted) failed.value = true
  }
}

watch(() => [props.uid, props.eventId, props.index] as const, read, { immediate: true })
onBeforeUnmount(release)
</script>

<template>
  <a v-if="url" data-test="comment-image" :href="url" target="_blank" rel="noopener" class="block w-fit rounded-md focus-visible:outline-2 focus-visible:outline-primary">
    <img :src="url" :alt="ITEM_ACTIVITY_IMAGE_ALT" class="max-h-48 max-w-full rounded-md border border-line-strong bg-card object-contain" />
  </a>
  <span v-else-if="failed" data-test="comment-image-failed" class="text-[0.8125rem] text-fg-muted">{{ ITEM_ACTIVITY_IMAGE_FAILED }}</span>
  <span v-else data-test="comment-image-loading" class="block h-24 w-32 rounded-md bg-card motion-safe:animate-pulse" aria-hidden="true" />
</template>
