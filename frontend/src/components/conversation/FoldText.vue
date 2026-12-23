<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

// A long text cut at `lines` with a way to read the rest. It measures what it holds, so a short one shows no button.
// `folded: false` keeps it whole (the last answer of a conversation is always whole).
const props = withDefaults(defineProps<{ folded?: boolean; height?: number; more?: string; less?: string }>(), { folded: true, height: 260, more: 'Ler tudo', less: 'Recolher' })
const body = ref<HTMLElement | null>(null)
const tall = ref(false)
const open = ref(false)
// A text a little taller than the limit is not worth a button.
const SLACK = 80
function measure() {
  tall.value = (body.value?.scrollHeight ?? 0) > props.height + SLACK
}
let observer: ResizeObserver | null = null
onMounted(() => {
  measure()
  if (typeof ResizeObserver === 'undefined' || !body.value?.firstElementChild) return
  observer = new ResizeObserver(measure)
  observer.observe(body.value.firstElementChild)
})
onBeforeUnmount(() => observer?.disconnect())
watch(() => props.folded, () => { void nextTick(measure) })
const cut = () => props.folded && tall.value && !open.value
defineExpose({ reveal: () => { open.value = true } })
</script>

<template>
  <div class="min-w-0">
    <!-- What takes the focus or is found inside opens it: nothing may be focused out of sight. -->
    <div ref="body" data-test="fold-text" :data-cut="cut() ? 'true' : undefined" :class="cut() ? 'fold-cut overflow-hidden' : ''" :style="cut() ? { maxHeight: `${height}px` } : undefined" @focusin="open = true"><div><slot /></div></div>
    <button v-if="folded && tall" type="button" data-test="fold-toggle" :aria-expanded="open" class="mt-1 h-8 cursor-pointer rounded-md border-0 bg-transparent px-0 text-[0.8125rem] font-medium text-fg-muted underline decoration-line-strong underline-offset-4 hover:text-fg focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:h-11" @click="open = !open">{{ open ? less : more }}</button>
  </div>
</template>

<style scoped>
/* The last lines fade: the text goes on. */
.fold-cut { -webkit-mask-image: linear-gradient(#000 calc(100% - 3.5rem), transparent); mask-image: linear-gradient(#000 calc(100% - 3.5rem), transparent); }
</style>
