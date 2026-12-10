<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { listSkills } from '../../api/bots'
import { errorMessage, openInEditor } from '../../api/http'
import { SKILLS_OPEN_FOLDER, SKILLS_OWN_NONE, SKILLS_READING, SKILLS_READ_ONLY } from '../../bots/textsSoul'
import type { BotSkill } from '../../types/api'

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
      <ul v-else class="m-0 flex list-none flex-col gap-2 p-0">
        <li
          v-for="skill in skills"
          :key="skill.path"
          data-test="skill-row"
          class="flex items-start gap-2 rounded-lg border border-line px-3 py-2"
        >
          <div class="flex min-w-0 grow flex-col gap-0.5">
            <span data-test="skill-name" class="truncate text-sm font-medium text-fg">{{ skill.name }}</span>
            <span v-if="skill.description" data-test="skill-description" class="text-xs leading-relaxed text-fg-muted">{{ skill.description }}</span>
          </div>
          <button
            type="button"
            data-test="skill-open"
            class="h-7 shrink-0 cursor-pointer rounded-md border border-line-strong bg-transparent px-2.5 text-xs font-medium text-fg hover:bg-card focus-visible:outline-2 focus-visible:outline-primary"
            @click="open(skill)"
          >{{ SKILLS_OPEN_FOLDER }}</button>
        </li>
      </ul>
      <p data-test="skills-read-only" class="m-0 text-xs text-fg-subtle">{{ SKILLS_READ_ONLY }}</p>
    </template>
    <p v-if="error" data-test="skills-error" role="alert" class="m-0 text-sm text-diff-del-fg">{{ error }}</p>
  </section>
</template>
