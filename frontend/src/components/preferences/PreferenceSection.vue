<script setup lang="ts">
import GroupHeader from '../ui/GroupHeader.vue'

// A group of choices of a subject: the title on the thin line, at most one sentence, and the rows.
defineProps<{ title: string; hint?: string; hintId?: string }>()
</script>

<template>
  <section class="flex min-w-0 flex-col" :aria-label="title">
    <GroupHeader :title="title"><template v-if="$slots.icon" #icon><slot name="icon" /></template><slot name="actions" /></GroupHeader>
    <p v-if="hint || $slots.hint" :id="hintId" class="m-0 max-w-[68ch] pt-3 text-[0.8125rem] leading-relaxed text-fg-muted"><slot name="hint">{{ hint }}</slot></p>
    <slot />
  </section>
</template>
