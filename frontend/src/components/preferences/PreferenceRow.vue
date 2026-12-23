<script setup lang="ts">
// One choice: its name, one line of what it changes, and the control at the end of the line (or below, with `stack`).
defineProps<{ label: string; hint?: string; hintId?: string; controlId?: string; stack?: boolean }>()
</script>

<template>
  <div data-test="preference-row" class="flex min-w-0 border-b border-line py-3.5" :class="stack ? 'flex-col gap-3' : 'flex-wrap items-center gap-x-6 gap-y-2.5'">
    <div class="min-w-0" :class="stack ? '' : 'flex-1 basis-52'">
      <component :is="controlId ? 'label' : 'div'" :for="controlId" class="flex items-center gap-2 text-sm font-medium text-fg"><slot name="mark" />{{ label }}</component>
      <p v-if="hint || $slots.hint" :id="hintId" class="m-0 mt-0.5 max-w-[62ch] text-[0.8125rem] leading-relaxed text-fg-muted"><slot name="hint">{{ hint }}</slot></p>
    </div>
    <!-- A switch is small to look at; on a touch screen it answers in the area around it. -->
    <div class="flex max-w-full min-w-0 flex-wrap items-center gap-2 pointer-coarse:[&_[role=switch]]:before:absolute pointer-coarse:[&_[role=switch]]:before:-inset-3 pointer-coarse:[&_[role=switch]]:before:content-['']"><slot /></div>
  </div>
</template>
