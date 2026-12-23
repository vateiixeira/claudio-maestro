import { describe, expect, it } from 'vitest'
import { deriveDisplay, displayStateLabel, isWorking } from '../sessionState'
import { makeSession } from '../test/factories'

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

  it('worker parado fica em "waiting" (repouso), nunca em segundo plano, igual ao backend', () => {
    expect(deriveDisplay('idle', false, 'waiting', false, false, false).display_state).toBe('waiting')
    expect(deriveDisplay('error', false, 'waiting', false, false, false).display_state).toBe('waiting')
    expect(deriveDisplay('awaiting_decision', false, 'waiting', false, false, false).display_state).toBe('waiting')
    // Subagente rodando continua sendo trabalho em segundo plano.
    expect(deriveDisplay('idle', false, 'waiting', false, true, false).display_state).toBe('background')
    expect(deriveDisplay('running', false, 'waiting', false, false, false).display_state).toBe('running')
    expect(deriveDisplay('idle', true, 'finished', false, false, false).display_state).toBe('finished')
  })

  it('o rótulo de um worker em repouso é "Em repouso", e não "Já respondeu" nem "Em segundo plano"', () => {
    const worker = { orchestration_role: 'worker' as const, display_state: 'waiting' as const, unread: false, state: 'idle' as const }
    expect(displayStateLabel(worker)).toBe('Em repouso')
    expect(displayStateLabel({ ...worker, state: 'error' })).toBe('Em repouso')
    expect(isWorking(worker)).toBe(false)
    // O pedido de ferramenta continua chamando a pessoa.
    expect(displayStateLabel({ ...worker, state: 'awaiting_decision', pending_kind: 'tool' })).toBe('Espera você')
  })

  it('o rótulo falado de uma marcada não lida, sem pedido real, é "Já respondeu"', () => {
    expect(displayStateLabel({ display_state: 'waiting', unread: true, state: 'idle', mark: 'blocked' })).toBe('Já respondeu')
    expect(displayStateLabel({ display_state: 'waiting', unread: true, state: 'idle' })).toBe('Espera você')
    expect(displayStateLabel({ display_state: 'waiting', unread: false, state: 'idle', mark: 'blocked', pending_kind: 'tool' })).toBe('Espera você')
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

describe('ronda de automação que parou com erro', () => {
  const round = makeSession({
    bot: { id: 'b1', name: 'Ana', mascot: 'A1', color: '#b3dbf4', home: false }, automation_run: { automation_id: 'a1', run_id: 'r1', run_number: 1 },
    display_state: 'waiting', state: 'error',
  })

  it('diz o erro em vez de "Já respondeu"', () => {
    expect(displayStateLabel(round)).toBe('Parou com erro')
  })

  it('finalizada continua "Finalizada"', () => {
    expect(displayStateLabel({ ...round, display_state: 'finished' })).toBe('Finalizada')
  })
})
