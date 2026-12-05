import { afterEach, describe, expect, it, vi } from 'vitest'
import { getVersion } from '@tauri-apps/api/app'
import { relaunch } from '@tauri-apps/plugin-process'
import { check, type Update } from '@tauri-apps/plugin-updater'
import { checkDesktopUpdate, installDesktopUpdate } from '../desktopUpdater'

vi.mock('@tauri-apps/api/app', () => ({ getVersion: vi.fn() }))
vi.mock('@tauri-apps/plugin-process', () => ({ relaunch: vi.fn() }))
vi.mock('@tauri-apps/plugin-updater', () => ({ check: vi.fn() }))

afterEach(() => vi.clearAllMocks())

function availableUpdate(): Update {
  return {
    version: '0.14.0',
    body: 'Novidades',
    date: '2026-12-05T12:00:00Z',
    close: vi.fn(async () => {}),
    downloadAndInstall: vi.fn(async () => {}),
  } as unknown as Update
}

describe('updater desktop', () => {
  it('converte o manifesto nativo no estado da interface', async () => {
    vi.mocked(getVersion).mockResolvedValue('0.13.0')
    vi.mocked(check).mockResolvedValue(availableUpdate())
    const state = await checkDesktopUpdate()
    expect(state.current).toBe('0.13.0')
    expect(state.latest).toMatchObject({
      version: '0.14.0', notes: 'Novidades',
      url: 'https://github.com/vateiixeira/claudio-maestro/releases/tag/v0.14.0',
    })
  })

  it('instala o pacote verificado e reinicia', async () => {
    const update = availableUpdate()
    vi.mocked(getVersion).mockResolvedValue('0.13.0')
    vi.mocked(check).mockResolvedValue(update)
    vi.mocked(relaunch).mockResolvedValue(undefined)
    vi.mocked(update.downloadAndInstall).mockImplementation(async (onProgress) => {
      onProgress?.({ event: 'Finished' })
    })
    await checkDesktopUpdate()
    const progress = vi.fn()
    const installed = vi.fn()
    await installDesktopUpdate(progress, installed)
    expect(progress).toHaveBeenCalledWith({ event: 'Finished' })
    expect(installed).toHaveBeenCalledOnce()
    expect(relaunch).toHaveBeenCalledOnce()
  })

  it('fecha o manifesto anterior e devolve null quando não há versão nova', async () => {
    const previous = availableUpdate()
    vi.mocked(getVersion).mockResolvedValue('0.13.0')
    vi.mocked(check).mockResolvedValueOnce(previous)
    await checkDesktopUpdate()
    vi.mocked(check).mockResolvedValueOnce(null)
    await expect(checkDesktopUpdate()).resolves.toEqual({ current: '0.13.0', latest: null })
    expect(previous.close).toHaveBeenCalledOnce()
  })
})
