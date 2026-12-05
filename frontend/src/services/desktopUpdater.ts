import { getVersion } from '@tauri-apps/api/app'
import { relaunch } from '@tauri-apps/plugin-process'
import { check, type DownloadEvent, type Update } from '@tauri-apps/plugin-updater'
import type { ReleaseInfo } from '../types/api'

const RELEASES_URL = 'https://github.com/vateiixeira/claudio-maestro/releases'
let pending: Update | null = null

export async function checkDesktopUpdate(): Promise<{ current: string; latest: ReleaseInfo | null }> {
  const current = await getVersion()
  if (pending) await pending.close()
  pending = await check({ timeout: 30_000 })
  if (!pending) return { current, latest: null }
  return {
    current,
    latest: {
      version: pending.version,
      url: `${RELEASES_URL}/tag/v${pending.version}`,
      notes: pending.body ?? '',
      published_at: pending.date ? Date.parse(pending.date) / 1000 : null,
    },
  }
}

export function hasDesktopUpdate(): boolean {
  return pending !== null
}

export async function installDesktopUpdate(
  onProgress: (event: DownloadEvent) => void,
  onInstalled: () => void,
): Promise<void> {
  if (!pending) throw new Error('Nenhuma atualização desktop foi verificada.')
  const update = pending
  await update.downloadAndInstall(onProgress)
  onInstalled()
  pending = null
  await relaunch()
}
