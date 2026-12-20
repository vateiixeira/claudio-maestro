<script setup lang="ts">
import { computed, watch } from 'vue'
import { GITHUB_CONNECTION_UNCONFIRMED, GITHUB_WONT_FIRE } from '../../bots/textsGitHub'
import { useBotGitHubStore } from '../../stores/botGitHub'
import type { Automation } from '../../types/automations'

const props = defineProps<{ automation: Automation }>()
const store = useBotGitHubStore()

const botId = computed(() => {
  const { bot, on } = props.automation
  const hasGitHubRule = on?.some((rule) => typeof rule === 'object' && rule !== null && 'source' in rule && rule.source === 'github')
  return hasGitHubRule ? bot?.botId : undefined
})
watch(botId, (id) => { if (id) void store.load(id) }, { immediate: true })

const note = computed(() => {
  const status = botId.value ? store.entries.get(botId.value)?.state?.status : undefined
  if (status === 'unread') return GITHUB_CONNECTION_UNCONFIRMED
  if (status === 'signed-out' || status === 'missing') return GITHUB_WONT_FIRE
  return null
})
</script>

<template>
  <span v-if="note" data-test="github-wont-fire" class="block text-xs text-secondary-soft">{{ note }}</span>
</template>
