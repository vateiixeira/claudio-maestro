/// <reference types="node" />
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { open as openDialog } from '@tauri-apps/plugin-dialog'

vi.mock('@tauri-apps/plugin-dialog', () => ({ open: vi.fn() }))
import { configureRuntime, initializeRuntime } from '../../runtime'
import { listProjects, pickFolder } from '../http'
import { EventSocket, type SocketLike } from '../socket'
import { TerminalSocket } from '../terminalSocket'

const viteConfig = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), '../../../vite.config.ts'), 'utf8')

function fakeSocket(): SocketLike & { send(data: string): void } {
  return {
    onopen: null, onclose: null, onerror: null, onmessage: null,
    close: vi.fn(), send: vi.fn(),
  }
}

const desktop = {
  mode: 'desktop' as const,
  httpBase: 'http://127.0.0.1:41234',
  wsBase: 'ws://127.0.0.1:41234',
  token: 'a'.repeat(64),
}

afterEach(() => {
  configureRuntime({ mode: 'web', httpBase: '', wsBase: '', token: null })
  vi.unstubAllGlobals()
})

describe('runtime desktop', () => {
  it('usa o host do backend no proxy de uma porta frontend separada', () => {
    expect(viteConfig).toContain("'/api': { target: backend, changeOrigin: true }")
    expect(viteConfig).toContain("'/ws': { target: backend, ws: true, changeOrigin: true }")
  })

  it('inicializa a configuração pelo bootstrap nativo', async () => {
    vi.stubGlobal('window', { __TAURI_INTERNALS__: {} })
    const load = vi.fn(async () => ({
      http_base: desktop.httpBase,
      ws_base: desktop.wsBase,
      token: desktop.token,
    }))
    await expect(initializeRuntime(load)).resolves.toEqual(desktop)
  })

  it('prefixa REST e envia bearer somente no desktop', async () => {
    configureRuntime(desktop)
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => new Response('[]', { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    await listProjects()
    expect(fetchMock.mock.calls[0]![0]).toBe(`${desktop.httpBase}/api/projects`)
    const headers = new Headers(fetchMock.mock.calls[0]![1]?.headers)
    expect(headers.get('authorization')).toBe(`Bearer ${desktop.token}`)
    expect(headers.get('x-maestro')).toBe('1')
  })

  it('usa o seletor nativo de pastas sem chamar a API web', async () => {
    configureRuntime(desktop)
    vi.mocked(openDialog).mockResolvedValue('/home/vi/projeto')
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    await expect(pickFolder()).resolves.toEqual({ path: '/home/vi/projeto' })
    expect(openDialog).toHaveBeenCalledWith({ directory: true, multiple: false })
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('usa a base e os subprotocolos no socket de eventos', () => {
    configureRuntime(desktop)
    const createSocket = vi.fn(() => fakeSocket())
    const socket = new EventSocket({ url: `${desktop.wsBase}/ws`, createSocket })
    socket.connect()
    expect(createSocket).toHaveBeenCalledWith(`${desktop.wsBase}/ws`, [
      'maestro.v1', `maestro-auth-${desktop.token}`,
    ])
  })

  it('usa a base e os subprotocolos no socket do terminal', () => {
    configureRuntime(desktop)
    const createSocket = vi.fn(() => fakeSocket())
    new TerminalSocket('a b', true, createSocket)
    expect(createSocket).toHaveBeenCalledWith(`${desktop.wsBase}/ws/terminal/a%20b?open=1`, [
      'maestro.v1', `maestro-auth-${desktop.token}`,
    ])
  })
})
