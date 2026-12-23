<script setup lang="ts">
import { BTN } from '../ui/buttonStyles'

// One subject of the preferences: its name, one line of what is decided here, and its sections. When the values could not
// be read, the reason and the way to try again come first.
defineProps<{ title: string; lead?: string; loadError?: string | null; retryTest?: string; errorTest?: string }>()
defineEmits<{ retry: [] }>()
</script>

<template>
  <div class="flex max-w-3xl flex-col gap-9">
    <header class="flex flex-col gap-1">
      <h2 class="m-0 text-xl leading-tight font-semibold tracking-tight text-fg">{{ title }}</h2>
      <p v-if="lead || $slots.lead" class="m-0 max-w-[68ch] text-sm leading-relaxed text-fg-muted"><slot name="lead">{{ lead }}</slot></p>
    </header>
    <div v-if="loadError" :data-test="errorTest" class="flex flex-wrap items-center gap-3 border-l-2 border-diff-del-fg pl-3.5">
      <p role="alert" class="m-0 min-w-0 flex-1 basis-64 text-sm text-diff-del-fg">{{ loadError }}</p>
      <button type="button" :data-test="retryTest" :class="BTN" @click="$emit('retry')">Tentar de novo</button>
    </div>
    <slot />
  </div>
</template>
