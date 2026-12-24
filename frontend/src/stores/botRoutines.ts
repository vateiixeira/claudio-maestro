import { defineStore } from 'pinia'
import { ref } from 'vue'
import { updateBot } from '../api/bots'
import * as api from '../api/botRoutines'
import { ApiError, errorMessage } from '../api/http'
import { adoptBot } from '../bots/botActions'
import type { LookAroundPatch, TidyUpPatch, TidyUpView, UpNext } from '../types/botRoutines'
import { useBotsStore } from './bots'
import { useNoticeStore } from './notice'

/** Events that come close together become one reading. */
const COALESCE_MS = 250
/** The key of the reading of the counts (the readings of a bot use its id). */
const UNSEEN_KEY = '\0unseen'
/** A look or a tidy-up the person asked for that no reading shows going, ending or failing is dropped from `looking` / `tidying` after this long. */
const WORKING_DEADLINE_MS = 15_000

/**
 * The routines of the bots: the Suggestions of the Look around (`upNext`), the memory tidy-up (`tidy`) and how many suggestions are
 * new for each bot (`unseen`). `bindRealtime` calls `reload` on `bots.changed` and on reconnect: readings that come within 250 ms are
 * one, and a reading that ends after a newer one of the same thing started is dropped.
 *
 * `memoryVersion` counts, per bot, the times its memory was changed from here (an undone tidy-up): the screens that show the memory read it again.
 *
 * `looking` and `tidying` are the optimistic state of "Olhar agora" and "Arrumar agora": from the click until a reading says the run
 * is going on (or that a new one already ended), or until the backend refuses. Readings never show a notice; the actions do.
 */
export const useBotRoutinesStore = defineStore('botRoutines', () => {
  /** `null` while the bot's Look around is off. */
  const upNext = ref<Record<string, UpNext | null>>({})
  const tidy = ref<Record<string, TidyUpView>>({})
  const unseen = ref<Record<string, number>>({})
  const looking = ref<Set<string>>(new Set())
  const tidying = ref<Set<string>>(new Set())
  const memoryVersion = ref<Record<string, number>>({})

  // Per thing read: a reading only writes if nothing newer of the same thing started or changed it after it began.
  const tickets = new Map<string, number>()
  const bump = (key: string): number => {
    const next = (tickets.get(key) ?? 0) + 1
    tickets.set(key, next)
    return next
  }
  const current = (key: string, ticket: number): boolean => tickets.get(key) === ticket

  // What the last look / tidy-up was when the person asked for a new one: a different one means the new one ended.
  const lookBaseline = new Map<string, number | undefined>()
  // The tidy-up has no `last` for a run that changed nothing or failed, so its end is also seen by the error changing, or by a deadline.
  const tidyBaseline = new Map<string, { at: number | undefined; error: string | null; failure: string | undefined }>()
  const tidyDeadlines = new Map<string, ReturnType<typeof setTimeout>>()
  const lookDeadlines = new Map<string, ReturnType<typeof setTimeout>>()
  // Every bot read (or being read for the first time): what `reload` reads again. A bot that is gone (404) leaves it.
  const known = new Set<string>()

  function stopTidying(botId: string): void {
    const timer = tidyDeadlines.get(botId)
    if (timer) clearTimeout(timer)
    tidyDeadlines.delete(botId)
    tidying.value = without(tidying.value, botId)
  }

  function stopLooking(botId: string): void {
    const timer = lookDeadlines.get(botId)
    if (timer) clearTimeout(timer)
    lookDeadlines.delete(botId)
    looking.value = without(looking.value, botId)
  }

  /** The reading says the tidy-up asked for is going on, or already ended (a new `last`, or a new failure). */
  function tidySettled(botId: string, view: TidyUpView): boolean {
    const before = tidyBaseline.get(botId)
    return view.running || view.last?.at !== before?.at || view.error !== before?.error || view.failure !== before?.failure
  }

  const notice = (failure: unknown) => useNoticeStore().show(errorMessage(failure))

  function without(set: Set<string>, id: string): Set<string> {
    const next = new Set(set)
    next.delete(id)
    return next
  }

  function omit<T>(record: Record<string, T>, id: string): Record<string, T> {
    const rest = { ...record }
    delete rest[id]
    return rest
  }

  /** A bot that is gone: nothing of it stays, nothing of it is read again and a reading on its way is dropped. */
  function forget(botId: string): void {
    bump(botId)
    known.delete(botId)
    stopLooking(botId)
    stopTidying(botId)
    upNext.value = omit(upNext.value, botId)
    tidy.value = omit(tidy.value, botId)
    unseen.value = omit(unseen.value, botId)
  }

  /** Reads the Suggestions and the tidy-up of a bot. Never throws: a failure leaves what there was. */
  async function loadBot(botId: string): Promise<void> {
    const ticket = bump(botId)
    known.add(botId)
    try {
      const [up, view] = await Promise.all([api.getUpNext(botId), api.getTidyUp(botId)])
      if (!current(botId, ticket)) return
      upNext.value = { ...upNext.value, [botId]: up ?? null }
      tidy.value = { ...tidy.value, [botId]: view }
      if (looking.value.has(botId) && (up?.state.running || up?.state.lastLookedAt !== lookBaseline.get(botId))) stopLooking(botId)
      if (tidying.value.has(botId) && tidySettled(botId, view)) stopTidying(botId)
    } catch (failure) {
      // The bot is gone: nothing of it is read again. Any other failure leaves the screen with what it had; the next event reads again.
      if (failure instanceof ApiError && failure.status === 404 && current(botId, ticket)) forget(botId)
    }
  }

  /** Reads how many suggestions are new for each bot. Never throws. */
  async function loadUnseen(): Promise<void> {
    const ticket = bump(UNSEEN_KEY)
    try {
      const counts = await api.getUnseen()
      if (current(UNSEEN_KEY, ticket)) unseen.value = counts
    } catch {
      // Same as `loadBot`.
    }
  }

  let timer: ReturnType<typeof setTimeout> | null = null
  let waiting: { promise: Promise<void>; resolve: () => void } | null = null

  /** Reads again, after 250 ms: the counts and every bot already read. Whatever asks during that time shares the reading. */
  function reload(): Promise<void> {
    if (!waiting) {
      let resolve!: () => void
      const promise = new Promise<void>((done) => { resolve = done })
      waiting = { promise, resolve }
    }
    timer ??= setTimeout(run, COALESCE_MS)
    return waiting.promise
  }

  async function run(): Promise<void> {
    const done = waiting!
    waiting = null
    timer = null
    try {
      await Promise.all([loadUnseen(), ...[...known].map(loadBot)])
    } finally {
      done.resolve()
    }
  }

  /** "Olhar agora". The bot stays in `looking` until a reading says the look is on (or 15 s pass); a refusal goes to the notice bar. */
  async function lookNow(botId: string): Promise<boolean> {
    lookBaseline.set(botId, upNext.value[botId]?.state.lastLookedAt)
    looking.value = new Set(looking.value).add(botId)
    try {
      await api.lookNow(botId)
    } catch (failure) {
      stopLooking(botId)
      notice(failure)
      return false
    }
    // Safety net, as in `tidyNow`: a look that fails before it is recorded shows in no reading.
    clearTimeout(lookDeadlines.get(botId))
    lookDeadlines.set(botId, setTimeout(() => { stopLooking(botId); void loadBot(botId) }, WORKING_DEADLINE_MS))
    void loadBot(botId)
    return true
  }

  /** "Arrumar agora", the same way, with a deadline of 15 s for a run that no reading shows. */
  async function tidyNow(botId: string): Promise<boolean> {
    const before = tidy.value[botId]
    tidyBaseline.set(botId, { at: before?.last?.at, error: before?.error ?? null, failure: before?.failure })
    tidying.value = new Set(tidying.value).add(botId)
    try {
      await api.tidyNow(botId)
    } catch (failure) {
      stopTidying(botId)
      notice(failure)
      return false
    }
    // Safety net: if no reading settles it, the next one decides what the button says.
    clearTimeout(tidyDeadlines.get(botId))
    tidyDeadlines.set(botId, setTimeout(() => { stopTidying(botId); void loadBot(botId) }, WORKING_DEADLINE_MS))
    void loadBot(botId)
    return true
  }

  function dropItem(botId: string, suggestionId: string): void {
    const found = upNext.value[botId]
    if (!found) return
    bump(botId)
    upNext.value = { ...upNext.value, [botId]: { ...found, items: found.items.filter((item) => item.id !== suggestionId) } }
  }

  /** Starts a suggestion: the message for the Home Chat, or `null` (with the notice) when it is not there any more. */
  async function start(botId: string, suggestionId: string): Promise<string | null> {
    try {
      const { ask } = await api.startSuggestion(botId, suggestionId)
      dropItem(botId, suggestionId)
      return ask
    } catch (failure) {
      notice(failure)
      void loadBot(botId)
      return null
    }
  }

  async function dismiss(botId: string, suggestionId: string): Promise<boolean> {
    try {
      await api.dismissSuggestion(botId, suggestionId)
      dropItem(botId, suggestionId)
      return true
    } catch (failure) {
      notice(failure)
      void loadBot(botId)
      return false
    }
  }

  /** The person opened the Suggestions. It is not something they asked for, so a failure is silent: the count stays until the next reading. */
  async function markSeen(botId: string): Promise<boolean> {
    try {
      await api.markUpNextSeen(botId)
    } catch {
      return false
    }
    bump(UNSEEN_KEY)
    unseen.value = omit(unseen.value, botId)
    return true
  }

  /** Undoes the last tidy-up. False when it was not undone: the notice says why (the memory changed, a newer tidy-up took its place). */
  async function undo(botId: string, rowId: number): Promise<boolean> {
    try {
      const result = await api.undoTidyUp(botId, rowId)
      bump(botId)
      tidy.value = { ...tidy.value, [botId]: result.tidyUp }
      if (result.undone) memoryVersion.value = { ...memoryVersion.value, [botId]: (memoryVersion.value[botId] ?? 0) + 1 }
      if (result.message) useNoticeStore().show(result.message)
      return result.undone
    } catch (failure) {
      notice(failure)
      return false
    }
  }

  async function save(botId: string, changes: { look_around: LookAroundPatch } | { tidy_up: TidyUpPatch }): Promise<boolean> {
    try {
      adoptBot(useBotsStore(), await updateBot(botId, changes))
    } catch (failure) {
      notice(failure)
      return false
    }
    // Turning a routine on or off changes what the screens read (the Suggestions are null while the Look around is off).
    void loadBot(botId)
    return true
  }

  /** Changes the Look around of a bot; only the fields in `patch` go to the backend. */
  const setLookAround = (botId: string, patch: LookAroundPatch) => save(botId, { look_around: patch })

  /** Changes the tidy-up of a bot; only the fields in `patch` go to the backend. */
  const setTidyUp = (botId: string, patch: TidyUpPatch) => save(botId, { tidy_up: patch })

  return {
    upNext, tidy, unseen, looking, tidying, memoryVersion,
    forget, loadBot, loadUnseen, reload, lookNow, tidyNow, start, dismiss, markSeen, undo, setLookAround, setTidyUp,
  }
})
