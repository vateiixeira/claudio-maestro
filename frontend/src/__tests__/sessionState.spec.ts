import { describe, expect, it } from 'vitest'
import { deriveDisplay, displayStateLabel, isWorking } from '../sessionState'

describe('deriveDisplay', () => {
  it('fechada com o CLI no meio de um turno fica em execução', () => {
    expect(deriveDisplay('closed', false, 'waiting', true).display_state).toBe('running')
    expect(deriveDisplay('closed', false, 'waiting').display_state).toBe('waiting')
    expect(deriveDisplay('idle', false, 'waiting', true).display_state).toBe('waiting')
  })

  it('sessão ociosa com subagente rodando fica em segundo plano', () => {
    expect(deriveDisplay('idle', false, 'waiting', false, true).display_state).toBe('background')
    // The last turn failed or was interrupted: the person decides what comes next.
    expect(deriveDisplay('idle', false, 'waiting', false, true, true).display_state).toBe('waiting')
    expect(deriveDisplay('idle', false, 'waiting', false, false).display_state).toBe('waiting')
    // Without a client there is no subagent of the app: the flag is ignored.
    expect(deriveDisplay('closed', false, 'waiting', false, true).display_state).toBe('waiting')
    expect(deriveDisplay('closed', true, 'finished', false, true).display_state).toBe('finished')
  })

  it('o rótulo falado de uma marcada não lida, sem pedido real, é "Sua vez"', () => {
    expect(displayStateLabel({ display_state: 'waiting', unread: true, state: 'idle', mark: 'blocked' })).toBe('Sua vez')
    expect(displayStateLabel({ display_state: 'waiting', unread: true, state: 'idle' })).toBe('Aguardando você')
    expect(displayStateLabel({ display_state: 'waiting', unread: false, state: 'idle', mark: 'blocked', pending_kind: 'tool' })).toBe('Aguardando você')
  })
})

describe('em segundo plano', () => {
  it('tem rótulo próprio e conta como trabalho', () => {
    expect(displayStateLabel({ display_state: 'background', unread: true, state: 'idle' })).toBe('Em segundo plano')
    expect(isWorking({ display_state: 'background' })).toBe(true)
    expect(isWorking({ display_state: 'running' })).toBe(true)
    expect(isWorking({ display_state: 'waiting' })).toBe(false)
    expect(isWorking({ display_state: 'finished' })).toBe(false)
  })

  it('nunca aparece como interrompida', () => {
    expect(displayStateLabel({ display_state: 'background', unread: false, state: 'idle', interrupted: true })).toBe('Em segundo plano')
  })
})
