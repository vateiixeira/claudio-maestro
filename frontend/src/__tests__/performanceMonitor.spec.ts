/// <reference types="node" />
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { invoke } from '@tauri-apps/api/core'
import { configureRuntime } from '../runtime'
import {
  initializePerformanceMonitor,
  performanceMonitorEnabled,
  performanceMonitorError,
  setPerformanceMonitor,
} from '../performanceMonitor'

vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn() }))

const shellMonitor = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), '../../src-tauri/src/performance.rs'), 'utf8')

beforeEach(() => {
  localStorage.clear()
  vi.clearAllMocks()
  performanceMonitorEnabled.value = false
  performanceMonitorError.value = ''
  configureRuntime({ mode: 'desktop', httpBase: '', wsBase: '', token: null })
})

describe('preferência do monitor de FPS', () => {
  it('restaura a escolha salva e lê o estado do shell', async () => {
    localStorage.setItem('maestro:performance-monitor', 'true')
    vi.mocked(invoke).mockImplementation(async (command) => command === 'desktop_performance_status' ? true as never : undefined as never)
    await initializePerformanceMonitor()
    expect(invoke).toHaveBeenCalledWith('desktop_performance_set_enabled', { enabled: true })
    expect(performanceMonitorEnabled.value).toBe(true)
  })

  it('altera o shell na hora e guarda a escolha', async () => {
    vi.mocked(invoke).mockResolvedValue(undefined)
    await setPerformanceMonitor(true)
    expect(invoke).toHaveBeenCalledWith('desktop_performance_set_enabled', { enabled: true })
    expect(performanceMonitorEnabled.value).toBe(true)
    expect(localStorage.getItem('maestro:performance-monitor')).toBe('true')
    await setPerformanceMonitor(false)
    expect(localStorage.getItem('maestro:performance-monitor')).toBe('false')
  })

  it('não cobre a engrenagem de preferências', () => {
    expect(shellMonitor).toContain('position:fixed;right:8px;top:8px')
    expect(shellMonitor).not.toContain('position:fixed;left:8px;bottom:8px')
  })

  it('não chama Tauri no modo web', async () => {
    configureRuntime({ mode: 'web', httpBase: '', wsBase: '', token: null })
    await initializePerformanceMonitor()
    await setPerformanceMonitor(true)
    expect(invoke).not.toHaveBeenCalled()
  })
})
