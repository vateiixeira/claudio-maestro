<script setup lang="ts">
import { computed } from 'vue'
import { useBotsStore } from '../stores/bots'

// Skeleton of the bot's page: its name. The chat and the side panel come with the screens that follow.
const props = defineProps<{ id: string }>()
const bots = useBotsStore()
const bot = computed(() => bots.byId(props.id))
</script>

<template>
  <div class="h-full min-w-0 overflow-y-auto bg-surface">
    <div class="mx-auto flex w-full max-w-[1280px] flex-col gap-6 px-4 py-6 lg:px-10 lg:py-9">
      <h1 data-test="bot-name" class="m-0 min-w-0 text-2xl font-semibold tracking-tight">{{ bot?.name ?? '' }}</h1>
    </div>
  </div>
</template>
