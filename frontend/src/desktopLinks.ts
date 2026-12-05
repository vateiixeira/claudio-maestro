import { invoke } from '@tauri-apps/api/core'
import { openUrl } from '@tauri-apps/plugin-opener'
import { getRuntime } from './runtime'

export function bindDesktopLinks(): () => void {
  if (getRuntime().mode !== 'desktop') return () => {}
  const onClick = (event: MouseEvent): void => {
    if (event.defaultPrevented || event.button !== 0) return
    const target = event.target
    if (!(target instanceof Element)) return
    const anchor = target.closest<HTMLAnchorElement>('a[target="_blank"]')
    if (!anchor) return
    const raw = anchor.getAttribute('href')
    if (!raw) return
    const url = new URL(raw, window.location.href)
    if (url.protocol === 'http:' || url.protocol === 'https:') {
      if (url.origin === window.location.origin) {
        event.preventDefault()
        void invoke('desktop_open_reader', { path: `${url.pathname}${url.search}${url.hash}` })
      } else {
        event.preventDefault()
        void openUrl(url.toString())
      }
      return
    }
    if (url.origin === window.location.origin) {
      event.preventDefault()
      void invoke('desktop_open_reader', { path: `${url.pathname}${url.search}${url.hash}` })
    } else {
      event.preventDefault()
    }
  }
  document.addEventListener('click', onClick)
  return () => document.removeEventListener('click', onClick)
}
