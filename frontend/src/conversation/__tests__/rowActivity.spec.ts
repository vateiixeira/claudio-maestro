import { describe, expect, it } from 'vitest'
import { sessionActivity } from '../rowActivity'
import { makeSession } from '../../test/factories'

const plan = { path: 'p.md', title: 'Plano', total: 5, done: 2, current: { number: 3, title: 'Revisar a tarefa' } }

describe('sessionActivity', () => {
  it('espera que pede você vira waiting', () => {
    expect(sessionActivity(makeSession({ display_state: 'waiting', state: 'awaiting_decision', pending_kind: 'plan', unread: true })))
      .toEqual({ kind: 'waiting', text: 'Plano para aprovar' })
  })

  it('espera comum não é waiting', () => {
    expect(sessionActivity(makeSession({ display_state: 'waiting', unread: false, digest_short: 'Resumo curto' })))
      .toEqual({ kind: 'summary', text: 'Resumo curto' })
  })

  it('com o plano parado (espera comum, nada rodando) a atividade continua sendo a tarefa atual', () => {
    expect(sessionActivity(makeSession({ display_state: 'waiting', unread: false, cli_running: false, plan })))
      .toEqual({ kind: 'plan', text: 'Revisar a tarefa' })
  })

  it('o plano vem antes da ação', () => {
    expect(sessionActivity(makeSession({ display_state: 'running', plan, last_action: 'Bash: pnpm test' })))
      .toEqual({ kind: 'plan', text: 'Revisar a tarefa' })
  })

  it('reconhece comando, subagente e ação', () => {
    expect(sessionActivity(makeSession({ display_state: 'running', last_action: 'Bash: pnpm test' }))).toEqual({ kind: 'command', text: 'pnpm test' })
    expect(sessionActivity(makeSession({ display_state: 'running', last_action: 'Agent: Revisar o diff' }))).toEqual({ kind: 'subagent', text: 'Revisar o diff' })
    expect(sessionActivity(makeSession({ display_state: 'running', last_action: 'Task: Rodar testes' }))).toEqual({ kind: 'subagent', text: 'Rodar testes' })
    expect(sessionActivity(makeSession({ display_state: 'running', last_action: 'Edit sessions.py' }))).toEqual({ kind: 'action', text: 'Edit sessions.py' })
  })

  it('cai no resumo curto e depois em nada', () => {
    expect(sessionActivity(makeSession({ display_state: 'running', last_action: null, digest_short: 'Gerando propostas' }))).toEqual({ kind: 'summary', text: 'Gerando propostas' })
    expect(sessionActivity(makeSession({ display_state: 'finished', digest_short: null }))).toBeNull()
  })

  describe('trabalho que dura', () => {
    const NOW = 1_790_003_600
    const since = (minutes: number) => NOW - minutes * 60
    const at = (s: number) => {
      const d = new Date(s * 1000)
      return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
    }

    it('em segundo plano conta o que roda e diz desde quando', () => {
      const session = makeSession({
        display_state: 'background', state: 'idle', subagents_running: true,
        background_items: [
          { kind: 'command', label: 'pnpm dev', since: since(30) },
          { kind: 'command', label: 'tail -f log', since: since(20) },
          { kind: 'subagent', label: 'Revisar o diff', since: since(10) },
        ],
      })
      expect(sessionActivity(session, NOW)).toEqual({ kind: 'background', text: `2 comandos · 1 subagente · desde ${at(since(30))}`, title: 'pnpm dev' })
    })

    it('usa o singular e conta monitores', () => {
      const session = makeSession({
        display_state: 'background', state: 'idle',
        background_items: [{ kind: 'monitor', label: 'Vigia o log', since: since(5) }, { kind: 'command', label: 'x', since: since(4) }],
      })
      expect(sessionActivity(session, NOW)?.text).toBe(`1 comando · 1 monitor · desde ${at(since(5))}`)
    })

    it('comando longo mostra há quanto tempo e o comando', () => {
      const session = makeSession({ display_state: 'running', state: 'running', last_action: 'Bash: pytest', long_tool: { label: 'pytest backend/tests', since: since(17) } })
      expect(sessionActivity(session, NOW)).toEqual({ kind: 'long_tool', text: 'Comando há 17 min · pytest backend/tests' })
    })

    it('parece parada vem antes do comando longo', () => {
      const session = makeSession({
        display_state: 'running', state: 'running', stalled_since: since(6),
        long_tool: { label: 'pytest', since: since(17) },
      })
      expect(sessionActivity(session, NOW)).toEqual({ kind: 'stalled', text: 'Parece parada · 6 min' })
    })

    it('o pedido a você e o plano continuam antes', () => {
      const plan = { path: 'p.md', title: 'Plano', total: 5, done: 2, current: { number: 3, title: 'Revisar a tarefa' } }
      expect(sessionActivity(makeSession({ display_state: 'running', plan, stalled_since: since(6) }), NOW)?.kind).toBe('plan')
    })
  })
})
