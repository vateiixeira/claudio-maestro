import { afterEach, describe, expect, it, vi } from 'vitest'
import { invoke } from '@tauri-apps/api/core'
import { openUrl } from '@tauri-apps/plugin-opener'
import { bindDesktopLinks } from '../desktopLinks'
import { configureRuntime } from '../runtime'

vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn() }))
vi.mock('@tauri-apps/plugin-opener', () => ({ openUrl: vi.fn() }))

afterEach(() => {
  document.body.replaceChildren()
  vi.clearAllMocks()
  configureRuntime({ mode: 'web', httpBase: '', wsBase: '', token: null })
})

function click(href: string): MouseEvent {
  const anchor = document.createElement('a')
  anchor.href = href
  anchor.target = '_blank'
  document.body.append(anchor)
  const event = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 })
  anchor.dispatchEvent(event)
  return event
}

describe('links desktop', () => {
  it('abre http e https externos no navegador do sistema', () => {
    configureRuntime({ mode: 'desktop', httpBase: 'http://127.0.0.1:1', wsBase: '', token: 'x' })
    const unbind = bindDesktopLinks()
    const event = click('https://github.com/vateiixeira/claudio-maestro')
    expect(event.defaultPrevented).toBe(true)
    expect(openUrl).toHaveBeenCalledWith('https://github.com/vateiixeira/claudio-maestro')
    expect(invoke).not.toHaveBeenCalled()
    unbind()
  })

  it('abre leitores internos em outra janela nativa', () => {
    configureRuntime({ mode: 'desktop', httpBase: 'http://127.0.0.1:1', wsBase: '', token: 'x' })
    const unbind = bindDesktopLinks()
    click('/sessions/s1/ver?caminho=plano.md')
    expect(invoke).toHaveBeenCalledWith('desktop_open_reader', {
      path: '/sessions/s1/ver?caminho=plano.md',
    })
    unbind()
  })

  it('não intercepta o modo web', () => {
    bindDesktopLinks()
    click('https://example.com')
    expect(openUrl).not.toHaveBeenCalled()
    expect(invoke).not.toHaveBeenCalled()
  })
})
