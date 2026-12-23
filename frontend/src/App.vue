<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, provide, ref, watch, watchEffect } from 'vue'
import { RouterView, useRoute, useRouter } from 'vue-router'
import { onItemLinkClick } from './bots/itemRoute'
import { useEventSocket } from './api/socket'
import { MOBILE_NAVIGATION_KEY } from './mobileNavigation'
import ConnectionIndicator from './components/ConnectionIndicator.vue'
import AppHeader from './components/shell/AppHeader.vue'
import BottomBar from './components/shell/BottomBar.vue'
import MoreSheet from './components/shell/MoreSheet.vue'
import SearchPalette from './components/shell/SearchPalette.vue'
import AppSidebar from './components/sidebar/AppSidebar.vue'
import { loadEverything } from './stores/realtime'
import { useLayoutStore } from './stores/layout'
import { documentTitle } from './documentTitle'
import { useWaitingCount } from './shellNav'
import { useSessionsStore } from './stores/sessions'
import NewBotDialog from './components/bots/NewBotDialog.vue'
import NewConversationModal from './components/NewConversationModal.vue'
import NoticeBar from './components/ui/NoticeBar.vue'
import UpdateModal from './components/updates/UpdateModal.vue'
import { sessionRoute } from './bots/routes'
import { useCurrentPlace } from './currentPlace'
import { shouldOpenNewConversation } from './newConversationShortcut'
import { nextNeedsYou } from './nextNeedsYou'
import { shouldGoToNextNeedsYou } from './nextNeedsYouShortcut'
import { useBotsStore } from './stores/bots'
import { useNewBotStore } from './stores/newBot'
import { useNewConversationStore } from './stores/newConversation'
import { useSearchStore } from './stores/search'
import { useUpdatesStore } from './stores/updates'

const layout = useLayoutStore()
const socket = useEventSocket()
const sessions = useSessionsStore()

const waiting = useWaitingCount()
const route = useRoute()
const router = useRouter()
const compactViewport = ref(window.innerWidth < 1024)
const navMenuOpen = ref(false)
// Below 1024 px the column and the names in the header give way to the bar at the bottom and its "Mais" sheet.
const compact = compactViewport
// Behind a conversation the screen is all for it: no header, no bar. Its own header has the button that raises the sheet.
const immersive = computed(() => compact.value && (route.name === 'session' || route.name === 'bot' || (route.name === 'project' && typeof route.query.sessao === 'string')))
let navMenuTrigger: HTMLElement | null = null
function closeNavMenu(restoreFocus = true) {
  navMenuOpen.value = false
  if (restoreFocus) void nextTick(() => navMenuTrigger?.isConnected && navMenuTrigger.focus())
}
function resizeNavigation() {
  compactViewport.value = window.innerWidth < 1024
  if (!compactViewport.value) closeNavMenu(false)
}
function toggleNavMenu(trigger: HTMLElement) {
  if (navMenuOpen.value) return closeNavMenu()
  navMenuTrigger = trigger
  navMenuOpen.value = true
}
provide(MOBILE_NAVIGATION_KEY, { enabled: immersive, open: navMenuOpen, toggle: toggleNavMenu })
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
const search = useSearchStore()
const place = useCurrentPlace()
// The conversation in view, full screen, beside its project (`?sessao=`) or on the page of its bot: the "next" one is never it.
function currentSessionId(): string | null {
  if (route.name === 'session') return String(route.params.id)
  if (route.name === 'bot') return typeof route.query.chat === 'string' ? route.query.chat : useBotsStore().byId(String(route.params.id))?.chat_session_id ?? null
  if (route.name === 'project' && typeof route.query.sessao === 'string') return route.query.sessao
  return null
}
function onKey(event: KeyboardEvent) {
  // The sheet and the search answer their own keys.
  if (bare.value || navMenuOpen.value || search.isOpen || newConversation.isOpen || newBot.isOpen) return
  if (shouldOpenNewConversation(event)) {
    event.preventDefault()
    newConversation.open(place.projectId(), place.groupId())
    return
  }
  if (!shouldGoToNextNeedsYou(event)) return
  const next = nextNeedsYou(sessions.withBots, currentSessionId())
  if (!next) return
  event.preventDefault()
  void router.push(sessionRoute(next))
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
  <div v-else-if="ready" class="flex h-full flex-col overflow-hidden bg-bg text-sm leading-[1.45] text-fg">
    <AppHeader v-if="!immersive" :compact="compact" :inert="navMenuOpen || undefined" />
    <!-- The column says it on the desktop; without the column it would only be inside "Mais". -->
    <ConnectionIndicator v-if="compact && !navMenuOpen" class="mx-2 my-1.5 shrink-0" :status="socket.status.value" />
    <div class="flex min-h-0 flex-1" :inert="navMenuOpen || undefined">
      <AppSidebar v-if="!compact" />
      <main class="relative min-w-0 flex-1 overflow-y-auto bg-surface">
        <RouterView />
      </main>
    </div>
    <BottomBar v-if="compact && !immersive" :more-open="navMenuOpen" :inert="navMenuOpen || undefined" @more="toggleNavMenu" />
    <MoreSheet v-if="compact && navMenuOpen" :everywhere="immersive" @close="closeNavMenu" />
    <SearchPalette />
    <NewConversationModal v-if="newConversation.isOpen" />
    <NewBotDialog v-if="newBot.isOpen" />
    <UpdateModal v-if="updates.modalOpen" />
    <NoticeBar />
  </div>
</template>
