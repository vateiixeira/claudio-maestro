<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = withDefaults(defineProps<{ eager?: boolean }>(), { eager: false })
const emit = defineEmits<{ shown: [] }>()

const root = ref<HTMLElement | null>(null)
const visible = ref(props.eager || typeof IntersectionObserver === 'undefined')
let observer: IntersectionObserver | null = null

function show() {
  if (visible.value) return
  visible.value = true
  observer?.disconnect()
  void nextTick(() => emit('shown'))
}

watch(() => props.eager, (eager) => { if (eager) show() })
onMounted(() => {
  if (visible.value || !root.value) return
  observer = new IntersectionObserver((hits) => {
    if (hits.some((hit) => hit.isIntersecting)) show()
  }, {
    root: root.value.closest<HTMLElement>('[data-test="conversation-scroller"]'),
    rootMargin: '800px 0px',
  })
  observer.observe(root.value)
})
onBeforeUnmount(() => observer?.disconnect())
</script>

<template>
  <div ref="root" class="flex scroll-mt-9 flex-col gap-3.5 focus-visible:outline-2 focus-visible:outline-primary" :style="visible ? undefined : { minHeight: '600px' }">
    <slot v-if="visible" />
  </div>
</template>
