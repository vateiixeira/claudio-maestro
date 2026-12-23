<script setup lang="ts">
import { computed } from 'vue'
import DisplayStateIcon from '../DisplayStateIcon.vue'
import SidebarSessionRow from './SidebarSessionRow.vue'
import { errorMessage } from '../../api/http'
import { withoutBotStarted } from '../../bots/startedByBot'
import { needsYou } from '../../conversation/needsYou'
import { isCollapsed, setCollapsed } from '../../sidebarCollapse'
import { sidebarFilter } from '../../sidebarFilter'
import { filteredProjectTree } from '../../sidebarTree'
import { useBotsStore } from '../../stores/bots'
import { useGroupsStore } from '../../stores/groups'
import { useNoticeStore } from '../../stores/notice'
import { useSessionsStore } from '../../stores/sessions'
import type { SessionGroup } from '../../types/api'
import { removeGroup } from '../groups/removeGroup'
import IconChevron from '../icons/IconChevron.vue'
import IconClose from '../icons/IconClose.vue'
import IconGroup from '../icons/IconGroup.vue'

const props = defineProps<{ projectId: number }>()
const groups = useGroupsStore()
const sessions = useSessionsStore()
const bots = useBotsStore()
const notices = useNoticeStore()

// A group created in another project can hold conversations from several: the tree lists all of them.
// What a bot started stays in the "Bots" section. With the sidebar filter on, only the ones that match; a group with none is left out.
const tree = computed(() => {
  const filter = sidebarFilter.value
  const listed = withoutBotStarted(sessions.all, bots.settings.enabled)
  return filteredProjectTree(groups.visibleIn(props.projectId, sessions.all), listed, filter).map((item) => ({
    ...item,
    // The badge counts what the group shows.
    waiting: item.sessions.filter((s) => s.display_state === 'waiting' && needsYou(s)).length,
  }))
})
// Nothing is lost with a group, so it goes at once and the notice offers "Desfazer".
async function remove(group: SessionGroup) {
  try {
    await removeGroup(group)
  } catch (e) {
    notices.show(`O agrupador ${group.name} não foi removido. ${errorMessage(e)}`)
  }
}
const removeClass =
  'flex size-6 shrink-0 items-center justify-center rounded-md text-fg-subtle opacity-0 hover:bg-elevated hover:text-fg ' +
  'focus-visible:opacity-100 group-hover/row:opacity-100 group-focus-within/row:opacity-100 pointer-coarse:opacity-100'
const rowClass = 'flex min-h-[30px] items-center gap-2 rounded-lg px-2 no-underline hover:bg-card'
</script>

<template>
  <div class="flex flex-col gap-0.5 pl-6">
    <div v-for="item in tree" :key="item.group.id" data-test="sidebar-group" class="flex flex-col">
      <div class="group/row flex items-center">
        <button
          type="button"
          data-test="group-toggle"
          :aria-expanded="!isCollapsed('group', item.group.id)"
          :class="rowClass"
          class="min-w-0 grow text-left text-fg-muted hover:text-fg"
          @click="setCollapsed('group', item.group.id, !isCollapsed('group', item.group.id))"
        >
          <IconChevron :open="!isCollapsed('group', item.group.id)" :size="12" />
          <IconGroup :size="12" class="shrink-0" />
          <span class="min-w-0 grow truncate text-[0.8125rem]">{{ item.group.name }}</span>
          <span v-if="item.waiting" data-test="group-waiting" class="flex items-center gap-1 text-xs text-secondary">
            <DisplayStateIcon display="waiting" :size="11" />{{ item.waiting }}
          </span>
        </button>
        <button
          type="button"
          data-test="sidebar-group-remove"
          :aria-label="`Remover o agrupador ${item.group.name}`"
          :class="removeClass"
          @click="remove(item.group)"
        ><IconClose :size="12" /></button>
      </div>
      <template v-if="!isCollapsed('group', item.group.id)">
        <SidebarSessionRow
          v-for="s in item.sessions"
          :key="s.session_id"
          data-test="sidebar-session"
          class="ml-5"
          :session="s"
          :hide-project="s.project_id === projectId"
          nested
        />
      </template>
    </div>
  </div>
</template>
