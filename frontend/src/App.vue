<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, provide, ref, watch, watchEffect } from 'vue'
import { RouterView, useRoute, useRouter } from 'vue-router'
import { AUTOMATIONS_ROUTE, AUTOMATION_RUNS_ROUTE, AUTOMATION_RUN_ROUTE } from './automations/routes'
import { onItemLinkClick } from './bots/itemRoute'
import { MOBILE_NAVIGATION_KEY } from './mobileNavigation'
import AppSidebar from './components/sidebar/AppSidebar.vue'
import { loadEverything } from './stores/realtime'
import { useLayoutStore } from './stores/layout'
import { isDiscarded } from './conversation/marks'
import { needsYou } from './conversation/needsYou'
import { documentTitle } from './documentTitle'
import { useSessionsStore } from './stores/sessions'
import NewBotDialog from './components/bots/NewBotDialog.vue'
import NewConversationModal from './components/NewConversationModal.vue'
import NoticeBar from './components/ui/NoticeBar.vue'
import UpdateModal from './components/updates/UpdateModal.vue'
import { shouldOpenNewConversation } from './newConversationShortcut'
import { nextNeedsYou } from './nextNeedsYou'
import { shouldGoToNextNeedsYou } from './nextNeedsYouShortcut'
import { useNewBotStore } from './stores/newBot'
import { useNewConversationStore } from './stores/newConversation'
import { useUpdatesStore } from './stores/updates'

const layout = useLayoutStore()
const sessions = useSessionsStore()

const waiting = computed(() => sessions.withBots.filter((s) => s.display_state === 'waiting' && needsYou(s) && !isDiscarded(s)).length)
const route = useRoute()
const router = useRouter()
const compactViewport = ref(window.innerWidth < 1024)
const navMenuOpen = ref(false)
const compactRoutes = ['start', 'projects', 'project', 'bot', AUTOMATIONS_ROUTE, AUTOMATION_RUNS_ROUTE, AUTOMATION_RUN_ROUTE]
const compactNavigation = computed(() => compactViewport.value && compactRoutes.includes(String(route.name)))
let navMenuTrigger: HTMLElement | null = null
function closeNavMenu(restoreFocus = true) {
  navMenuOpen.value = false
  if (restoreFocus) void nextTick(() => navMenuTrigger?.isConnected && navMenuTrigger.focus())
}
function resizeNavigation() {
  compactViewport.value = window.innerWidth < 1024
  if (!compactViewport.value) closeNavMenu(false)
}
provide(MOBILE_NAVIGATION_KEY, {
  enabled: compactNavigation,
  open: navMenuOpen,
  toggle(trigger) {
    if (navMenuOpen.value) return closeNavMenu()
    navMenuTrigger = trigger
    navMenuOpen.value = true
    void nextTick(() => document.querySelector<HTMLElement>('.mobile-sidebar a[href]')?.focus())
  },
})
watch(() => route.fullPath, () => closeNavMenu(false))
onMounted(() => window.addEventListener('resize', resizeNavigation))
onBeforeUnmount(() => window.removeEventListener('resize', resizeNavigation))
// The reader page (route meta `bare`) is the document alone: no shell, no live connection.
const ready = ref(false)
const bare = computed(() => route.meta.bare === true)
watchEffect(() => { if (ready.value && !bare.value) document.title = documentTitle(waiting.value) })

const newConversation = useNewConversationStore()
const newBot = useNewBotStore()
const updates = useUpdatesStore()
// The project in view: a project page, or the project of the open conversation.
function currentProjectId(): number | null {
  if (route.name === 'project') return Number(route.params.id)
  if (route.name === 'session') return sessions.find(String(route.params.id))?.project_id ?? null
  return null
}
// The group of the open conversation, so a new one starts next to it.
// `null` = the conversation has no group; `undefined` = no conversation open, so no preference.
function currentGroupId(): number | null | undefined {
  if (route.name !== 'session') return undefined
  const session = sessions.find(String(route.params.id))
  return session ? (session.group_id ?? null) : undefined
}
// The conversation in view, full screen or beside its project (`?sessao=`): the "next" one is never it.
function currentSessionId(): string | null {
  if (route.name === 'session') return String(route.params.id)
  if (route.name === 'project' && typeof route.query.sessao === 'string') return route.query.sessao
  return null
}
function onKey(event: KeyboardEvent) {
  if (compactNavigation.value && navMenuOpen.value) {
    if (event.defaultPrevented || newConversation.isOpen || newBot.isOpen || updates.modalOpen) return
    if (event.key === 'Escape') { event.preventDefault(); closeNavMenu() }
    else if (event.key === 'Tab') {
      const focusable = [...document.querySelectorAll<HTMLElement>('.mobile-sidebar :is(a[href], button:not([disabled]), input:not([disabled]), summary, [tabindex="0"])')].filter((element) => element.getClientRects().length > 0)
      const first = focusable[0], last = focusable.at(-1)
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus() }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus() }
    }
    return
  }
  if (bare.value) return
  if (newConversation.isOpen || newBot.isOpen) return
  if (shouldOpenNewConversation(event)) {
    event.preventDefault()
    newConversation.open(currentProjectId(), currentGroupId())
    return
  }
  if (!shouldGoToNextNeedsYou(event)) return
  const next = nextNeedsYou(sessions.all, currentSessionId())
  if (!next) return
  event.preventDefault()
  void router.push({ name: 'session', params: { id: next.session_id } })
}
onMounted(() => document.addEventListener('keydown', onKey))
onBeforeUnmount(() => document.removeEventListener('keydown', onKey))

// The links to items in any rendered text (a chat, a run, a comment): one listener, whoever drew it.
const onClick = (event: MouseEvent) => onItemLinkClick(event, (path) => router.push(path))
onMounted(() => document.addEventListener('click', onClick))
onBeforeUnmount(() => document.removeEventListener('click', onClick))

onMounted(async () => {
  // Decides after the first route is known, so the reader tab never starts the shell.
  await router.isReady()
  ready.value = true
  if (bare.value) return
  void layout.restore()
  loadEverything().catch(() => {
    // The projects store keeps the error and the sidebar shows it.
  })
})
</script>

<template>
  <div v-if="ready && bare" class="h-full overflow-y-auto bg-surface text-sm leading-[1.45] text-fg">
    <RouterView />
  </div>
  <div v-else-if="ready" class="flex h-full overflow-hidden bg-bg text-sm leading-[1.45] text-fg">
    <button v-if="compactNavigation && navMenuOpen" type="button" class="mobile-nav-backdrop" aria-label="Fechar navegação" @click="closeNavMenu()" />
    <AppSidebar :class="{ 'mobile-sidebar': compactNavigation, 'is-open': compactNavigation && navMenuOpen }" :role="compactNavigation && navMenuOpen ? 'dialog' : undefined" :aria-modal="compactNavigation && navMenuOpen ? true : undefined" />
    <main :inert="compactNavigation && navMenuOpen ? true : undefined" class="relative min-w-0 flex-1 overflow-y-auto bg-surface">
      <RouterView />
    </main>
    <NewConversationModal v-if="newConversation.isOpen" />
    <NewBotDialog v-if="newBot.isOpen" />
    <UpdateModal v-if="updates.modalOpen" />
    <NoticeBar />
  </div>
</template>

<style scoped>
.mobile-sidebar { position:fixed; inset:0 auto 0 0; z-index:50; max-width:calc(100vw - 48px); box-shadow:12px 0 36px oklch(10% 0.005 250 / .2); }
.mobile-sidebar:not(.is-open) { display:none; }
.mobile-nav-backdrop { position:fixed; inset:0; z-index:40; border:0; background:oklch(10% 0.005 250 / .55); }
</style>
