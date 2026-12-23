<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, useId } from 'vue'
import { errorMessage, updateProject } from '../../api/http'
import { isChosenEmoji, setProjectEmoji } from '../../projectIdentity'
import { useProjectsStore } from '../../stores/projects'
import type { Project } from '../../types/api'
import { BTN, ERROR } from '../ui/buttonStyles'
import ProjectMark from '../ui/ProjectMark.vue'
import ProjectLook from './ProjectLook.vue'

// The mark of the project, on its own screen, is also how to change it. Each choice applies at once, everywhere the project
// shows, so nothing here has to be saved.
const props = defineProps<{ project: Project; size?: number }>()
const projects = useProjectsStore()
const emoji = computed(() => projects.emojiOf(props.project.id))

const open = ref(false)
const error = ref<string | null>(null)
const button = ref<HTMLButtonElement | null>(null)
const panel = ref<HTMLElement | null>(null)
const done = ref<HTMLButtonElement | null>(null)
const titleId = useId()

async function show() {
  error.value = null
  open.value = true
  document.addEventListener('keydown', onKey)
  await nextTick()
  done.value?.focus()
}
function hide() {
  open.value = false
  document.removeEventListener('keydown', onKey)
  void nextTick(() => button.value?.focus())
}
onBeforeUnmount(() => document.removeEventListener('keydown', onKey))

function onKey(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    event.preventDefault()
    hide()
    return
  }
  if (event.key !== 'Tab' || !panel.value) return
  const items = [...panel.value.querySelectorAll<HTMLElement>('button:not([disabled])')]
  const first = items[0], last = items.at(-1)
  const inside = panel.value.contains(document.activeElement)
  if (event.shiftKey && (!inside || document.activeElement === first)) { event.preventDefault(); last?.focus() }
  else if (!event.shiftKey && (!inside || document.activeElement === last)) { event.preventDefault(); first?.focus() }
}

// The last color asked for wins: an answer that arrives late does not bring an older one back.
let asked = 0
async function setColor(color: string) {
  const id = props.project.id
  const target = projects.byId(id)
  if (!target || target.color.toLowerCase() === color.toLowerCase()) return
  const mine = ++asked
  const previous = target.color
  error.value = null
  target.color = color
  try {
    await updateProject(id, { color })
  } catch (e) {
    if (mine !== asked) return
    const current = projects.byId(id)
    if (current) current.color = previous
    error.value = `A cor não mudou. ${errorMessage(e)}`
  }
}
</script>

<template>
  <button
    ref="button"
    type="button"
    data-test="project-look"
    aria-label="Mudar o emoji e a cor do projeto"
    title="Mudar o emoji e a cor"
    aria-haspopup="dialog"
    :aria-expanded="open"
    class="grid shrink-0 cursor-pointer place-items-center rounded-lg border-0 bg-transparent p-0 hover:outline-2 hover:outline-offset-2 hover:outline-line-strong focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
    @click="show"
  ><ProjectMark :project-id="project.id" :size="size ?? 44" /></button>
  <Teleport to="body">
    <div v-if="open" class="dialog-overlay" @mousedown.self.prevent="hide">
      <section ref="panel" role="dialog" aria-modal="true" :aria-labelledby="titleId" data-test="project-look-dialog" class="dialog-panel flex w-full max-w-[520px] flex-col gap-5 overflow-y-auto p-5">
        <div class="flex min-w-0 items-center gap-3">
          <ProjectMark :project-id="project.id" :size="44" />
          <h2 :id="titleId" class="m-0 min-w-0 text-lg font-semibold break-words">Emoji e cor de {{ project.name }}</h2>
        </div>
        <ProjectLook :emoji="emoji" :color="project.color" :resettable="isChosenEmoji(project.id)" @emoji="setProjectEmoji(project.id, $event)" @color="setColor" @reset="setProjectEmoji(project.id, null)" />
        <p v-if="error" role="alert" :class="ERROR">{{ error }}</p>
        <div class="dialog-actions flex justify-end"><button ref="done" type="button" data-test="project-look-done" :class="BTN" @click="hide">Pronto</button></div>
      </section>
    </div>
  </Teleport>
</template>
