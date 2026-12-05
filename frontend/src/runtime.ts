export interface RuntimeConfig {
  mode: 'web' | 'desktop'
  httpBase: string
  wsBase: string
  token: string | null
}

interface DesktopBootstrap {
  http_base: string
  ws_base: string
  token: string
}

const WEB_RUNTIME: RuntimeConfig = { mode: 'web', httpBase: '', wsBase: '', token: null }
let current: RuntimeConfig = { ...WEB_RUNTIME }

function isTauriWindow(): boolean {
  return typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window
}

async function loadDesktopBootstrap(): Promise<DesktopBootstrap> {
  const { invoke } = await import('@tauri-apps/api/core')
  return invoke<DesktopBootstrap>('desktop_bootstrap')
}

export function configureRuntime(config: RuntimeConfig): void {
  current = { ...config }
}

export function getRuntime(): RuntimeConfig {
  return current
}

export async function initializeRuntime(
  load: () => Promise<DesktopBootstrap> = loadDesktopBootstrap,
): Promise<RuntimeConfig> {
  if (!isTauriWindow()) {
    configureRuntime(WEB_RUNTIME)
    return current
  }
  const bootstrap = await load()
  configureRuntime({
    mode: 'desktop',
    httpBase: bootstrap.http_base,
    wsBase: bootstrap.ws_base,
    token: bootstrap.token,
  })
  return current
}

export function apiUrl(path: string): string {
  return current.mode === 'desktop' ? `${current.httpBase}${path}` : path
}

export function wsUrl(path: string): string {
  return current.mode === 'desktop' ? `${current.wsBase}${path}` : path
}

export function desktopAuthorization(): string | null {
  return current.token ? `Bearer ${current.token}` : null
}

export function desktopWebSocketProtocols(): string[] | undefined {
  return current.token ? ['maestro.v1', `maestro-auth-${current.token}`] : undefined
}
