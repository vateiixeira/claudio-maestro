import { ref } from 'vue'
import { getRuntime } from './runtime'

const STORAGE_KEY = 'maestro:performance-monitor'

export const performanceMonitorEnabled = ref(false)
export const performanceMonitorSaving = ref(false)
export const performanceMonitorError = ref('')
export function performanceMonitorSupported(): boolean {
  return getRuntime().mode === 'desktop'
}

let inFlight: Promise<void> | null = null

function readPreference(): boolean | null {
  try {
    const value = localStorage.getItem(STORAGE_KEY)
    return value === null ? null : value === 'true'
  } catch {
    return null
  }
}

async function invoke<T>(command: string, args?: Record<string, unknown>): Promise<T> {
  const { invoke: call } = await import('@tauri-apps/api/core')
  return call<T>(command, args)
}

async function initialize(): Promise<void> {
  if (!performanceMonitorSupported()) return
  performanceMonitorError.value = ''
  try {
    const saved = readPreference()
    if (saved !== null) await invoke('desktop_performance_set_enabled', { enabled: saved })
    performanceMonitorEnabled.value = await invoke<boolean>('desktop_performance_status')
  } catch {
    performanceMonitorError.value = 'Não foi possível ler a preferência do monitor de FPS.'
  }
}

export function initializePerformanceMonitor(): Promise<void> {
  if (!inFlight) inFlight = initialize().finally(() => { inFlight = null })
  return inFlight
}

export async function setPerformanceMonitor(enabled: boolean): Promise<void> {
  if (!performanceMonitorSupported() || performanceMonitorSaving.value) return
  performanceMonitorSaving.value = true
  performanceMonitorError.value = ''
  try {
    await invoke('desktop_performance_set_enabled', { enabled })
    performanceMonitorEnabled.value = enabled
    try {
      localStorage.setItem(STORAGE_KEY, String(enabled))
    } catch {
      performanceMonitorError.value = 'O monitor foi alterado, mas a escolha não pôde ser salva.'
    }
  } catch {
    performanceMonitorError.value = 'Não foi possível alterar o monitor de FPS.'
  } finally {
    performanceMonitorSaving.value = false
  }
}
