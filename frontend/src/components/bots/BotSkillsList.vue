<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { listSkills } from '../../api/bots'
import { errorMessage, openInEditor } from '../../api/http'
import { SKILLS_OPEN_FOLDER, SKILLS_OWN_NONE, SKILLS_READING, SKILLS_READ_ONLY } from '../../bots/textsSoul'
import type { BotSkill } from '../../types/api'
import { BTN_QUIET, ERROR } from '../ui/buttonStyles'

// The skills in the folder of the bot, to read only: name, description and a way to open the folder in the editor.
const props = defineProps<{ botId: string }>()

const skills = ref<BotSkill[] | null>(null)
const error = ref<string | null>(null)

onMounted(async () => {
  try {
    skills.value = await listSkills(props.botId)
  } catch (e) {
    error.value = errorMessage(e)
  }
})

async function open(skill: BotSkill) {
  error.value = null
  try {
    await openInEditor(skill.path)
  } catch (e) {
    error.value = errorMessage(e)
  }
}
</script>

<template>
  <section data-test="skills-list" class="flex flex-col gap-3">
    <p v-if="!skills && !error" data-test="skills-loading" class="m-0 text-sm text-fg-muted">{{ SKILLS_READING }}</p>
    <template v-else-if="skills">
      <p v-if="skills.length === 0" data-test="skills-empty" class="m-0 text-sm text-fg-muted">{{ SKILLS_OWN_NONE }}</p>
      <ul v-else class="m-0 flex list-none flex-col p-0">
        <li
          v-for="skill in skills"
          :key="skill.path"
          data-test="skill-row"
          class="flex items-start gap-3 border-b border-line py-2"
        >
          <div class="flex min-w-0 grow flex-col gap-0.5 py-1.5">
            <span data-test="skill-name" class="truncate text-sm font-medium text-fg">{{ skill.name }}</span>
            <span v-if="skill.description" data-test="skill-description" :title="skill.description" class="line-clamp-3 text-[0.8125rem] leading-relaxed text-fg-muted">{{ skill.description }}</span>
          </div>
          <button
            type="button"
            data-test="skill-open"
            :class="BTN_QUIET"
            @click="open(skill)"
          >{{ SKILLS_OPEN_FOLDER }}</button>
        </li>
      </ul>
      <p data-test="skills-read-only" class="m-0 text-[0.8125rem] text-fg-subtle">{{ SKILLS_READ_ONLY }}</p>
    </template>
    <p v-if="error" data-test="skills-error" role="alert" :class="ERROR">{{ error }}</p>
  </section>
</template>
