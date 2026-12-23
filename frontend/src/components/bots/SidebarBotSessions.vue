<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import BotAvatar from './BotAvatar.vue'
import DisplayStateIcon from '../DisplayStateIcon.vue'
import SidebarSessionRow from '../sidebar/SidebarSessionRow.vue'
import { sidebarItemClass } from '../sidebar/itemClass'
import { openSessions } from '../sidebar/openList'
import { botRoute } from '../../bots/routes'
import { startedByBot } from '../../bots/startedByBot'
import { ROW_WORKING, fill } from '../../bots/texts'
import { isDiscarded } from '../../conversation/marks'
import { isWorking } from '../../sessionState'
import { matchesSidebarFilter, sidebarFilter } from '../../sidebarFilter'
import { useBotsStore } from '../../stores/bots'
import { useSessionsStore } from '../../stores/sessions'
import type { Session, SessionBot } from '../../types/api'

// The open conversations of the bots in "Conversas abertas": one group per bot, in the place of a project's row, with the
// face of the bot and its name. Each conversation opens on the page of its bot. Never under a project.
// The rounds of its automations are left out: the "Bots" section lists them.
const sessions = useSessionsStore()
const bots = useBotsStore()
const route = useRoute()

interface Group {
  bot: Pick<SessionBot, 'id' | 'name' | 'mascot' | 'color'>
  sessions: Session[]
}

// The order of `openSessions` (what waits for you first) decides the order of the groups: a bot's first conversation places it.
const groups = computed<Group[]>(() => {
  const ofBots = sessions.withBots.filter((s) => s.bot && !startedByBot(s) && matchesSidebarFilter(s, sidebarFilter.value))
  const byBot = new Map<string, Group>()
  for (const session of openSessions(ofBots)) {
    const bot = session.bot!
    let group = byBot.get(bot.id)
    if (!group) {
      // What the bot is now, when the list of bots knows it; else what the conversation carried.
      group = { bot: bots.byId(bot.id) ?? bot, sessions: [] }
      byBot.set(bot.id, group)
    }
    group.sessions.push(session)
  }
  return [...byBot.values()]
})

// What the bot has going on: its chats that run, plus the workers it started, which this list leaves out. Without them an
// idle Home Chat would make a busy bot look stopped.
function workingIn(botId: string): number {
  const chats = sessions.withBots.filter((s) => s.bot?.id === botId && isWorking(s) && !isDiscarded(s)).length
  return chats + (bots.overview[botId]?.working ?? 0)
}

// One row is active at a time: the open chat's (the Home Chat when the page has no `?chat=`). The bot's own row is
// only active when none of the listed chats is the open one.
function chatOpen(botId: string, session: Session): boolean {
  if (route.name !== 'bot' || route.params.id !== botId) return false
  const open = route.query.chat
  return open === session.session_id || (!open && session.bot?.home === true)
}
const active = (group: Group) =>
  route.name === 'bot' && route.params.id === group.bot.id && !group.sessions.some((s) => chatOpen(group.bot.id, s))
</script>

<template>
  <template v-for="group in groups" :key="group.bot.id">
    <div data-test="bot-session-group" :data-bot-id="group.bot.id" class="mt-1.5 flex flex-col gap-px">
      <RouterLink
        data-test="bot-session-head"
        :to="botRoute(group.bot.id)"
        :aria-current="active(group) ? 'page' : 'false'"
        :class="[sidebarItemClass(active(group)), 'min-w-0 py-1 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary']"
      >
        <BotAvatar :bot="group.bot" :size="16" decorative />
        <span data-test="bot-session-name" :title="group.bot.name" class="min-w-0 grow truncate font-medium text-fg">{{ group.bot.name }}</span>
        <span
          v-if="workingIn(group.bot.id)"
          data-test="bot-session-running"
          :title="fill(ROW_WORKING, { count: workingIn(group.bot.id) })"
          class="flex shrink-0 items-center gap-1 text-xs font-semibold text-primary-soft"
        >
          <DisplayStateIcon display="running" :size="11" />{{ workingIn(group.bot.id) }}<span class="sr-only"> trabalhando</span>
        </span>
      </RouterLink>
      <div class="ml-[14px] flex flex-col gap-px border-l border-line pl-2">
        <SidebarSessionRow
          v-for="s in group.sessions"
          :key="s.session_id"
          data-test="project-session"
          :session="s"
          :bot-id="group.bot.id"
          hide-project
          nested
        />
      </div>
    </div>
  </template>
</template>
