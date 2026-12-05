<script setup lang="ts">
defineProps<{ open: boolean }>()

function lock(el: Element) {
  ;(el as HTMLElement).inert = true
  el.setAttribute('inert', '')
}
</script>

<template>
  <Transition name="collapse" @before-leave="lock">
    <div v-if="open" class="collapse-grid">
      <div class="collapse-inner"><slot /></div>
    </div>
  </Transition>
</template>

<style scoped>
.collapse-grid {
  display: grid;
  grid-template-rows: 1fr;
  /* Not the implicit `auto` column: it would grow to the content and keep long rows from truncating. */
  grid-template-columns: minmax(0, 1fr);
}
.collapse-inner {
  min-height: 0;
  min-width: 0;
}
.collapse-enter-active,
.collapse-leave-active {
  transition:
    opacity var(--motion-enter) var(--ease-maestro),
    transform var(--motion-enter) var(--ease-maestro);
}
.collapse-enter-from,
.collapse-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}
</style>
