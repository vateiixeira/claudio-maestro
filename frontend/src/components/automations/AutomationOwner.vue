<script setup lang="ts">
import { computed } from 'vue'
import { DELETED_BOT } from '../../automations/texts'
import { ORIGINS } from '../../identity'
import { useBotsStore } from '../../stores/bots'
import { useProjectsStore } from '../../stores/projects'
import type { Automation } from '../../types/automations'
import BotAvatar from '../bots/BotAvatar.vue'
import KindMark from '../ui/KindMark.vue'
import ProjectMark from '../ui/ProjectMark.vue'

// Whose the automation is: the face and the name of the bot, or the mark and the name of the project.
const props = withDefaults(defineProps<{ automation: Automation; size?: 16 | 20 | 24 }>(), { size: 20 })
const bots = useBotsStore()
const projects = useProjectsStore()

const bot = computed(() => (props.automation.bot ? bots.byId(props.automation.bot.botId) : undefined))
const name = computed(() => {
  const { bot: target, projectId, workspacePath } = props.automation
  if (target) return bot.value?.name ?? DELETED_BOT
  return (projectId === null ? undefined : projects.byId(projectId)?.name) ?? workspacePath ?? 'Sem projeto'
})
</script>

<template>
  <span class="inline-flex min-w-0 items-center gap-2" :title="name">
    <BotAvatar v-if="bot" :bot="bot" :size="size" decorative />
    <KindMark v-else-if="automation.bot" :identity="ORIGINS.bot" :size="size" />
    <ProjectMark v-else :project-id="automation.projectId" :size="size" />
    <span class="truncate">{{ name }}</span>
  </span>
</template>
