<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { errorMessage } from '../../api/http'
import { groupOptionLabel, selectorGroups } from '../../groupList'
import { useGroupsStore } from '../../stores/groups'
import { useProjectsStore } from '../../stores/projects'
import { useSessionsStore } from '../../stores/sessions'
import { LINK } from '../ui/buttonStyles'
import { removeGroup } from './removeGroup'

const props = defineProps<{ sessionId: string; projectId: number }>()

const NEW = '__new__'
const groups = useGroupsStore()
const sessions = useSessionsStore()

const projects = useProjectsStore()

// Every group is an option: a conversation may sit in a group created in another project.
const options = computed(() => selectorGroups(groups.groups, sessions.all, props.projectId))
const current = computed(() => {
  const id = sessions.find(props.sessionId)?.group_id
  return id != null && options.value.some((g) => g.id === id) ? String(id) : ''
})
const currentGroup = computed(() => options.value.find((g) => String(g.id) === current.value))
const busy = ref(false)
const error = ref<string | null>(null)
const creating = ref(false)
const newName = ref('')
const nameInput = ref<HTMLInputElement | null>(null)
const select = ref<HTMLSelectElement | null>(null)

async function run(call: () => Promise<void>): Promise<boolean> {
  busy.value = true
  error.value = null
  try {
    await call()
    return true
  } catch (e) {
    error.value = errorMessage(e)
    return false
  } finally {
    busy.value = false
  }
}

// The group is gone from the select; the notice offers to undo it.
async function remove() {
  const group = currentGroup.value
  if (!group) return
  if (await run(() => removeGroup(group))) {
    await nextTick()
    select.value?.focus()
  }
}

async function onChange(event: Event) {
  const value = (event.target as HTMLSelectElement).value
  if (value === NEW) {
    // The select goes back to the real group until the new one exists.
    if (select.value) select.value.value = current.value
    creating.value = true
    newName.value = ''
    error.value = null
    await nextTick()
    nameInput.value?.focus()
    return
  }
  const ok = await run(() => sessions.setGroup(props.sessionId, value ? Number(value) : null))
  // A failed move leaves the select on the group the session really has.
  if (!ok && select.value) select.value.value = current.value
}

async function createAndMove() {
  const ok = await run(async () => {
    const group = await groups.create(props.projectId, newName.value)
    await sessions.setGroup(props.sessionId, group.id)
  })
  if (ok) creating.value = false
}
</script>

<template>
  <dt class="text-fg-muted">Agrupador</dt>
  <dd class="m-0 flex min-w-0 flex-col gap-1">
    <select
      ref="select"
      :id="`prop-group-${sessionId}`"
      name="group"
      data-test="prop-group"
      aria-label="Agrupador"
      :value="current"
      :disabled="busy"
      class="h-9 min-w-0 rounded-lg border border-line-strong bg-panel px-2 text-sm text-fg focus-visible:outline-2 focus-visible:outline-primary pointer-coarse:h-11"
      @change="onChange"
    >
      <option value="">Nenhum</option>
      <option v-for="g in options" :key="g.id" :value="String(g.id)">{{ groupOptionLabel(g, projectId, projects.projects) }}</option>
      <option :value="NEW">Novo agrupador…</option>
    </select>
    <button v-if="currentGroup" type="button" data-test="prop-group-remove" :disabled="busy" :class="[LINK, 'cursor-pointer self-start border-0 bg-transparent p-0 disabled:opacity-50 pointer-coarse:min-h-11']" @click="remove">Remover agrupador</button>
    <input
      v-if="creating"
      ref="nameInput"
      v-model="newName"
      :id="`prop-group-new-${sessionId}`"
      name="group-name"
      data-test="prop-group-new"
      aria-label="Nome do novo agrupador"
      placeholder="Nome do agrupador"
      maxlength="80"
      :disabled="busy"
      class="field h-9 text-sm"
      @keydown.enter.prevent="createAndMove"
      @keydown.esc.prevent="creating = false"
    />
    <p v-if="error" role="alert" class="m-0 text-[0.8125rem] text-diff-del-fg">{{ error }}</p>
  </dd>
</template>
