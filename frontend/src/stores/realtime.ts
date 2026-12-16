import type { EventSocket } from '../api/socket'
import type { AgentProvider } from '../types/api'
import type { WsEvent } from '../types/events'
import { useAutomationsStore } from './automations'
import { useBotsStore } from './bots'
import { useBotRoutinesStore } from './botRoutines'
import { useBotItemsStore } from './botItems'
import { notifyAutomation, notifyItemAsked } from '../notifications'
import { useClaudeCliStore } from './claudeCli'
import { useClosureStore } from './closure'
import { useDeliveriesStore } from './deliveries'
import { useDigestStore } from './digest'
import { useGitStore } from './git'
import { useGitDetailsStore } from './gitDetails'
import { useGroupsStore } from './groups'
import { useLabelsStore } from './labels'
import { useLayoutStore } from './layout'
import { useModelsStore } from './models'
import { useOrchestrationStore } from './orchestration'
import { useProjectsStore } from './projects'
import { useSessionsStore } from './sessions'
import { useUpdatesStore } from './updates'
import { useUsageStore } from './usage'

/** Loads projects and then the sessions of each one. */
export async function loadEverything(): Promise<void> {
  const projects = useProjectsStore()
  const sessions = useSessionsStore()
  // The bots are secondary and do not wait for the projects: a failure leaves the section empty until the next load.
  void useBotsStore().load().catch(() => {})
  await projects.load()
  const git = useGitStore()
  // Branches are secondary: a failure leaves the project without them.
  projects.projects.forEach((p) => void git.load(p.id).catch(() => {}))
  useGitDetailsStore().reloadOpen()
  void useModelsStore().reload()
  // The version line is secondary: a failure only hides it.
  void useUpdatesStore().load().catch(() => {})
  // The usage meter is secondary: a failure keeps the last numbers.
  void useUsageStore().load().catch(() => {})
  // The "new Claude" notice is secondary: a failure only hides it.
  void useClaudeCliStore().load().catch(() => {})
  // A failure leaves the menu without groups until the next load.
  void useGroupsStore().load().catch(() => {})
  // A failure leaves the labels out of the badges until the next load.
  void useLabelsStore().load().catch(() => {})
  await sessions.loadAll(projects.projects.map((p) => p.id))
}

/**
 * Feeds `session.state` and `session.title` into the sessions store, and reloads
 * everything after the socket comes back (events sent while it was down are lost).
 */
export interface RealtimeOptions {
  /** Where the click on the notice of a bot's question goes: the item, in the page of its bot. */
  openItem?: (botId: string, uid: string) => void
  /** Where the click on the notice of an automation goes: the conversation it names. */
  openSession?: (sessionId: string) => void
}

export function bindRealtime(socket: EventSocket, options: RealtimeOptions = {}): () => void {
  const sessions = useSessionsStore()
  // What a bot's conversation does changes what the bot shows (unread, replying, pending, its chats): the summary and the chats of that bot are read again.
  const touchBot = (event: WsEvent) => {
    const botId = sessions.find(event.session_id)?.bot?.id
    if (botId) void useBotsStore().reload({ botId })
  }
  const offs = [
    socket.on('session.state', (event) => { sessions.applyEvent(event); touchBot(event) }),
    socket.on('session.title', (event) => sessions.applyEvent(event)),
    socket.on('session.updated', (event) => { sessions.applyEvent(event); touchBot(event) }),
    // A bot was created, changed, paused or removed, or the section's switches changed (global events).
    socket.on('bots.changed', () => {
      void useBotsStore().reload()
      // The Suggestions, the tidy-up and the counts of new ones follow the bots.
      void useBotRoutinesStore().reload()
    }),
    // An item of a bot changed: its summary (Needs you, pending) changes with it, and so do the groups already on screen and the Inbox.
    socket.on('bots.items_changed', (event) => {
      const botId = (event.data as { botId?: unknown } | null)?.botId
      void useBotsStore().reload(typeof botId === 'string' ? { botId } : { overviewOnly: true })
      const items = useBotItemsStore()
      items.touch(typeof botId === 'string' ? botId : undefined)
      if (typeof botId === 'string' && items.tracks(botId)) void items.reload(botId)
      void items.reloadNeedsYou()
    }),
    // A bot asked the person something on an item (the backend already left out the paused and muted bots).
    socket.on('bots.item_asked', (event) => { notifyItemAsked(event.data, options.openItem ?? (() => {})) }),
    // An automation or one of its runs changed (global event, already spaced out by the backend): the store reads the list again.
    socket.on('automations.changed', () => void useAutomationsStore().reload()),
    // An automation of a bot has something to tell (the backend already left out the paused and muted bots).
    socket.on('bots.automation_notice', (event) => { notifyAutomation(event.data, options.openSession ?? (() => {})) }),
    // The index was reread from the CLI history: sessions and hidden counts changed.
    socket.on('project.synced', (event) => {
      const projectId = (event.data as { project_id?: number } | null)?.project_id
      if (typeof projectId !== 'number') return
      sessions.loadForProject(projectId).catch(() => {})
      useProjectsStore().load().catch(() => {})
    }),
    // Created, renamed or removed in some project: the list is small, reload it all.
    socket.on('groups.changed', () => {
      useGroupsStore().load().catch(() => {})
    }),
    // Created, recolored, renamed or removed: the catalog is small, reload it all.
    socket.on('labels.changed', () => {
      useLabelsStore().load().catch(() => {})
    }),
    socket.on('project.git', (event) => useGitStore().applyEvent(event)),
    socket.on('models.updated', (event) => {
      const data = event.data as { models?: unknown; provider?: AgentProvider } | null
      useModelsStore().apply(data?.models, data?.provider ?? 'claude')
    }),
    socket.on('app.update', (event) => useUpdatesStore().apply(event.data)),
    socket.on('app.update.progress', (event) => useUpdatesStore().applyProgress(event.data)),
    socket.on('claude_cli.state', (event) => useClaudeCliStore().apply(event.data)),
    socket.on('app.usage', (event) => useUsageStore().apply(event.data)),
    // The digest agent wrote a summary, or its state changed (both global events).
    socket.on('session.digest', (event) => useDigestStore().applyDigest(event.data)),
    socket.on('digest.status', (event) => useDigestStore().applyStatus(event.data)),
    socket.on('session.closure', (event) => useClosureStore().applyClosure(event.data)),
    // A delivery record was created or changed (global event).
    socket.on('delivery.updated', (event) => useDeliveriesStore().applyEvent(event.data)),
    // Workers started, finished or asked something (global event, already spaced out by the backend): only the dock on screen is read again.
    socket.on('orchestration.changed', () => {
      useOrchestrationStore().reloadWatched()
      // The workers of the bots are in their summary.
      void useBotsStore().reload({ overviewOnly: true })
    }),
    socket.onReconnect(() => {
      useOrchestrationStore().reloadWatched()
      useDigestStore().invalidate()
      useClosureStore().invalidate()
      void useDigestStore().refreshStatus()
      // Events sent while the socket was down are lost: reread the day on screen.
      const deliveries = useDeliveriesStore()
      if (deliveries.date) void deliveries.load(deliveries.date)
      // The startup read of the preferences failed: read them again now.
      const layout = useLayoutStore()
      if (!layout.loadedFromServer) void layout.restore()
      // The chats the bots' pages already show are reread too (`load` reads the list, the summary and the switches only).
      void useBotsStore().reload()
      void useBotRoutinesStore().reload()
      // Runs may have started or ended while the socket was down.
      void useAutomationsStore().reload()
      // The items that wait for you may have changed while the socket was down (the Inbox lists them).
      const items = useBotItemsStore()
      void items.reloadNeedsYou()
      // The boards and the item pages on screen are behind too: the groups already read, and every open page of an item.
      for (const botId of Object.keys(items.groups)) void items.reload(botId)
      items.touch()
      loadEverything().catch(() => {
        // The projects store keeps the error; the sidebar shows it.
      })
    }),
  ]
  return () => offs.forEach((off) => off())
}
