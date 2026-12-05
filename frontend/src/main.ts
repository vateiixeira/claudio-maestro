import './migrateStorage'
import { createApp } from 'vue'
import { createPinia } from 'pinia'
import './style.css'
import App from './App.vue'
import { createAppRouter } from './router'
import { useEventSocket } from './api/socket'
import { bindRealtime } from './stores/realtime'
import { applyUiScale, uiScale } from './uiScale'
import { applyTheme, theme } from './theme'
import { bindNotifications, bindOrgNotifications } from './notifications'
import { useSessionsStore } from './stores/sessions'
import { useOrgStore } from './stores/org'
import { startLive } from './liveStart'
import { initializeRuntime } from './runtime'
import { bindDesktopLinks } from './desktopLinks'
import { initializePerformanceMonitor } from './performanceMonitor'

function isDesktopWindow(): boolean {
  return '__TAURI_INTERNALS__' in window
}

async function revealDesktopWindow(): Promise<void> {
  if (!isDesktopWindow()) return
  const { invoke } = await import('@tauri-apps/api/core')
  await invoke('desktop_ui_ready')
}

function showBootstrapError(): void {
  const root = document.querySelector('#app')
  if (!root) return
  const container = document.createElement('main')
  const title = document.createElement('h1')
  title.textContent = 'Não foi possível iniciar o Cláudio Maestro'
  const text = document.createElement('p')
  text.textContent = 'O backend local não respondeu. Tente iniciar o aplicativo novamente.'
  const retry = document.createElement('button')
  retry.textContent = 'Tentar novamente'
  retry.addEventListener('click', async () => {
    retry.disabled = true
    try {
      if (isDesktopWindow()) {
        const { invoke } = await import('@tauri-apps/api/core')
        await invoke('desktop_restart_backend')
      }
      window.location.reload()
    } catch {
      retry.disabled = false
    }
  })
  container.append(title, text, retry)
  root.replaceChildren(container)
}

async function bootstrap(): Promise<void> {
  try {
    await initializeRuntime()
    await initializePerformanceMonitor()
  } catch {
    showBootstrapError()
    await revealDesktopWindow()
    return
  }

  const router = createAppRouter()
  const app = createApp(App).use(createPinia()).use(router)
  void startLive(router, () => {
    const socket = useEventSocket()
    bindRealtime(socket)
    socket.connect()
    bindNotifications(useSessionsStore(), (id) => void router.push({ name: 'session', params: { id } }))
    bindOrgNotifications(useOrgStore(), (path) => void router.push(path))
  })

  applyUiScale(uiScale.value)
  applyTheme(theme.value)
  app.mount('#app')
  bindDesktopLinks()
  await revealDesktopWindow()
}

void bootstrap()
