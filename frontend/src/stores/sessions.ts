import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import * as api from '../api/http'
import { deriveDisplay } from '../sessionState'
import { useBotsStore } from './bots'
import type { AgentProvider, Session, SessionMark, SessionUpdate } from '../types/api'
import type { SessionStateData, SessionTitleData, WsEvent } from '../types/events'

/** Sessions indexed by project, kept up to date by the session events. */
export const useSessionsStore = defineStore('sessions', () => {
  // Newest first, as the backend lists them.
  const byProject = ref<Record<number, Session[]>>({})
  const loaded = ref(false)
  // Projects whose first load failed: they hold no data, not "no sessions".
  const failed = ref(new Set<number>())
  /** Every project was read at least once; false after a load in which a project failed and had no data. */
  const complete = computed(() => loaded.value && failed.value.size === 0)

  // Ordering is by arrival, not by `seq`: the backend's `seq` restarts at 0 when it
  // restarts or drops a session from memory. `clock` ticks on every request and
  // event; a listing loses to an event of the same session that arrived after it was sent.
  let clock = 0
  const lastEventAt = new Map<string, number>()
  // Each listing of a project takes a ticket; only the newest ticket may write.
  const listTicket = new Map<number, number>()

  // The conversations of the bots, by session id. A bot's conversation never sits under a project (its hidden project is
  // no project of the person's), so `all` leaves them out: only the screens that list bots' conversations ask for `withBots`.
  const botSessions = ref<Record<string, Session>>({})

  /** The conversations of the projects, newest first. */
  const all = computed<Session[]>(() =>
    Object.values(byProject.value)
      .flat()
      .sort((a, b) => b.last_activity_at - a.last_activity_at),
  )

  /**
   * `all` plus the conversations of the bots (Início, Inbox and the Inbox counter). With "Ativar bots" off every bot surface
   * is gone, so it is `all` alone: the lists, the counters and the notifications leave the bots out.
   */
  const withBots = computed<Session[]>(() => {
    if (!useBotsStore().settings.enabled) return all.value
    return [...all.value, ...Object.values(botSessions.value)].sort((a, b) => b.last_activity_at - a.last_activity_at)
  })

  function forProject(projectId: number): Session[] {
    return byProject.value[projectId] ?? []
  }

  function find(sessionId: string): Session | undefined {
    const ofBot = botSessions.value[sessionId]
    if (ofBot) return ofBot
    for (const list of Object.values(byProject.value)) {
      const session = list.find((s) => s.session_id === sessionId)
      if (session) return session
    }
    return undefined
  }

  /** Keeps what an event brought if it arrived after the request (`sentAt`) left. */
  function fresher(incoming: Session, sentAt: number): Session {
    if ((lastEventAt.get(incoming.session_id) ?? 0) > sentAt) return find(incoming.session_id) ?? incoming
    return incoming
  }

  /**
   * The listing, plus sessions of the project it could not know yet: created or
   * announced by an event after the request (`sentAt`) left.
   */
  function merged(projectId: number, sessions: Session[], sentAt: number): Session[] {
    const listed = new Set(sessions.map((s) => s.session_id))
    const newer = forProject(projectId).filter(
      (s) => !listed.has(s.session_id) && (lastEventAt.get(s.session_id) ?? 0) > sentAt,
    )
    return [...newer, ...sessions.map((s) => fresher(s, sentAt))]
  }

  /** A Look around or a tidy-up of a bot: no list of the person's holds it (the backend leaves it out of the listings;
   * its events and the answers of the requests still name it, and are ignored here). */
  function isBackground(session: Pick<Session, 'background'>): boolean {
    return !!session.background
  }

  function setForProject(projectId: number, listed: Session[], sentAt = Infinity): void {
    const sessions = listed.filter((s) => !isBackground(s))
    failed.value.delete(projectId)
    const heldHere = Object.values(botSessions.value).filter((s) => s.project_id === projectId)
    if (heldHere.length || sessions.some((s) => s.bot)) {
      // The hidden project of a bot: its conversations are the bot's, and the project itself holds none.
      // Like a project's list, the listing also takes out what it no longer has, unless an event announced it after the request.
      const listed = new Set(sessions.map((s) => s.session_id))
      for (const held of heldHere) {
        if (!listed.has(held.session_id) && !((lastEventAt.get(held.session_id) ?? 0) > sentAt)) delete botSessions.value[held.session_id]
      }
      for (const session of sessions) if (session.bot && !isNewerThanListing(session.session_id, sentAt)) botSessions.value[session.session_id] = session
      delete byProject.value[projectId]
      return
    }
    byProject.value[projectId] = merged(projectId, sessions, sentAt)
  }

  /** An event about the session arrived after the listing that holds it was requested. */
  function isNewerThanListing(sessionId: string, sentAt: number): boolean {
    return sessionId in botSessions.value && (lastEventAt.get(sessionId) ?? 0) > sentAt
  }

  function forgetProject(projectId: number): void {
    delete byProject.value[projectId]
    failed.value.delete(projectId)
  }

  function takeTicket(projectId: number): number {
    const ticket = ++clock
    listTicket.set(projectId, ticket)
    return ticket
  }

  async function loadForProject(projectId: number): Promise<Session[]> {
    const ticket = takeTicket(projectId)
    const sessions = await api.listSessions(projectId)
    if (listTicket.get(projectId) === ticket) setForProject(projectId, sessions, ticket)
    return forProject(projectId)
  }

  /** Rereads the project's CLI history on the backend and takes the sessions it returns. */
  async function sync(projectId: number): Promise<Session[]> {
    const ticket = takeTicket(projectId)
    const list = await api.syncProject(projectId)
    if (listTicket.get(projectId) === ticket) setForProject(projectId, list, ticket)
    return forProject(projectId)
  }

  /** Reloads the given projects and drops any other. A failing project keeps what it had. */
  async function loadAll(projectIds: number[]): Promise<void> {
    const tickets = projectIds.map(takeTicket)
    const botTicket = ++clock
    // One listing of everything brings the conversations of every bot, with no call per bot. It is secondary: a failure keeps what the bots had.
    const botListing = api.listAllSessions().catch(() => null)
    const results = await Promise.allSettled(projectIds.map((id) => api.listSessions(id)))
    const listedAll = await botListing
    const next: Record<number, Session[]> = {}
    // A rejected project with nothing to keep (or already failed before) stays "unknown"; a reload that
    // fails over data from an earlier load keeps that data and is not counted as a failure.
    const nextFailed = new Set<number>()
    projectIds.forEach((id, index) => {
      const result = results[index]!
      const current = listTicket.get(id) === tickets[index]
      if (result.status === 'rejected' && (!(id in byProject.value) || failed.value.has(id))) nextFailed.add(id)
      next[id] = result.status === 'fulfilled' && current ? merged(id, result.value.filter((s) => !isBackground(s)), tickets[index]!) : forProject(id)
    })
    byProject.value = next
    failed.value = nextFailed
    if (listedAll) setBotSessions(listedAll.filter((s) => s.bot && !isBackground(s)), botTicket)
    loaded.value = true
  }

  /** The conversations of the bots as the listing says, keeping the ones an event touched after it was requested. */
  function setBotSessions(listed: Session[], sentAt: number): void {
    const next: Record<string, Session> = {}
    for (const session of listed) {
      const known = botSessions.value[session.session_id]
      next[session.session_id] = known && (lastEventAt.get(session.session_id) ?? 0) > sentAt ? known : session
    }
    for (const [id, known] of Object.entries(botSessions.value)) {
      if (!(id in next) && (lastEventAt.get(id) ?? 0) > sentAt) next[id] = known
    }
    botSessions.value = next
  }

  /** A bot was deleted: its conversations leave the lists (the backend forgets them with it, and may still say that they closed). */
  function forgetBot(botId: string): void {
    for (const [id, session] of Object.entries(botSessions.value)) {
      if (session.bot?.id !== botId) continue
      delete botSessions.value[id]
      gone.add(id)
    }
  }

  /** Puts a whole session in place (new ones go to the top of their project). */
  function upsert(session: Session): void {
    if (isBackground(session)) return
    if (session.bot) {
      // A bot's conversation lives apart from the projects (and leaves one that held it before the bot was known).
      for (const other of Object.values(byProject.value)) {
        const at = other.findIndex((s) => s.session_id === session.session_id)
        if (at >= 0) other.splice(at, 1)
      }
      botSessions.value[session.session_id] = session
      return
    }
    delete botSessions.value[session.session_id]
    // A session that moved to another project leaves the old one.
    for (const [id, other] of Object.entries(byProject.value)) {
      if (Number(id) === session.project_id) continue
      const at = other.findIndex((s) => s.session_id === session.session_id)
      if (at >= 0) other.splice(at, 1)
    }
    const list = forProject(session.project_id)
    const index = list.findIndex((s) => s.session_id === session.session_id)
    if (index >= 0) list.splice(index, 1, session)
    else byProject.value[session.project_id] = [session, ...list]
  }

  async function create(projectId: number, groupId: number | null = null, provider: AgentProvider = 'claude'): Promise<Session> {
    const session = await api.createSession(projectId, groupId, provider)
    noteEvent(session.session_id)
    upsert(session)
    return session
  }

  /** Sends a PATCH and applies the answer unless an event arrived meanwhile. */
  async function patch(sessionId: string, changes: SessionUpdate): Promise<void> {
    const sentAt = ++clock
    const session = await api.updateSession(sessionId, changes)
    if ((lastEventAt.get(sessionId) ?? 0) > sentAt) return
    upsert(session)
  }

  async function setFinished(sessionId: string, finished: boolean): Promise<void> {
    await patch(sessionId, { finished })
  }

  async function rename(sessionId: string, title: string): Promise<void> {
    await patch(sessionId, { title })
  }

  async function setGroup(sessionId: string, groupId: number | null): Promise<void> {
    await patch(sessionId, { group_id: groupId })
  }

  async function setLabels(sessionId: string, labelIds: number[]): Promise<void> {
    const sentAt = ++clock
    const session = await api.setSessionLabels(sessionId, labelIds)
    if ((lastEventAt.get(sessionId) ?? 0) > sentAt) return
    upsert(session)
  }

  async function setMark(
    sessionId: string,
    mark: SessionMark | null,
    extra: { mark_note?: string | null; mark_until?: number | null } = {},
  ): Promise<void> {
    await patch(sessionId, { mark, ...extra })
  }

  async function setPriority(sessionId: string, priority: boolean): Promise<void> {
    await patch(sessionId, { priority })
  }

  function noteEvent(sessionId: string): void {
    lastEventAt.set(sessionId, ++clock)
  }

  // Sessions looked up after an event about a session this tab did not know. Kept
  // after success so a session the listing hides (finished long ago) is looked up once.
  const fetching = new Set<string>()

  /** Sessions that do not exist any more: a late event about one of them asks the backend nothing. */
  const gone = new Set<string>()

  /** A session created elsewhere (e.g. another tab): finds its project and reloads it. */
  function fetchUnknown(sessionId: string): void {
    if (fetching.has(sessionId) || gone.has(sessionId)) return
    fetching.add(sessionId)
    noteEvent(sessionId)
    api.getSession(sessionId)
      .then((snapshot) => (find(sessionId) || isBackground(snapshot) ? undefined : loadForProject(snapshot.project_id)))
      .catch((e) => {
        fetching.delete(sessionId)
        // 404 is final: the session does not exist, asking again will not change that.
        if (e instanceof api.ApiError && e.status === 404) gone.add(sessionId)
      })
  }

  /** Applies `session.updated`, `session.state` and `session.title`; anything else is ignored. */
  function applyEvent(event: WsEvent): void {
    if (event.type === 'session.updated') {
      noteEvent(event.session_id)
      upsert(event.data as Session)
      return
    }
    const session = find(event.session_id)
    if (!session) {
      if (event.type === 'session.state' || event.type === 'session.title') fetchUnknown(event.session_id)
      return
    }
    if (event.type === 'session.state') {
      const data = event.data as SessionStateData
      noteEvent(event.session_id)
      session.state = data.state
      session.error = data.error ?? null
      Object.assign(
        session,
        deriveDisplay(data.state, session.finished, session.display_state, session.cli_running ?? false, session.subagents_running ?? false, session.last_turn_failed ?? false),
      )
      // The summary with the new pending prompt comes in a `session.updated`; until
      // then an old reason ("Pede permissão") must not stay on screen.
      if (data.state !== 'awaiting_decision') {
        session.pending_kind = null
        session.pending_permission = null
      }
      session.seq = event.seq
    } else if (event.type === 'session.title') {
      noteEvent(event.session_id)
      session.title = (event.data as SessionTitleData).title
      session.seq = event.seq
    }
  }

  return {
    byProject, botSessions, loaded, complete, all, withBots, forProject, find, setForProject, forgetProject, forgetBot,
    loadForProject, loadAll, sync, create, upsert, setFinished, rename, setGroup, setLabels, setMark, setPriority, applyEvent,
  }
})
