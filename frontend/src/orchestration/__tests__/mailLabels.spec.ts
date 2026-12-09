import { describe, expect, it } from 'vitest'
import { dispatchTitles, mailTurnLabel } from '../mail'
import { makeDockRow } from '../../test/factories'
import type { CoordinatorDock } from '../../types/api'
import type { OriginMessage } from '../../types/conversation'

const start = (dispatchId: string, title: string): CoordinatorDock['timeline'][number] => ({ kind: 'start', at: 1, dispatchId, title, workerSessionId: null, followUp: false })
const message = (extra: Partial<OriginMessage> = {}): OriginMessage => ({ id: 'm1', from: 'dispatch:ctx_1', type: 'worker_done', priority: 'normal', subject: 'Terminei', first_line: 'ok', ...extra })

describe('títulos das Tasks por Dispatch', () => {
  it('junta as linhas do dock e as entradas "start" da linha do tempo', () => {
    const dock: CoordinatorDock = {
      rows: [makeDockRow({ dispatchId: 'ctx_a', title: 'Do dock' })],
      approvals: [],
      timeline: [start('ctx_b', 'Da linha do tempo'), { kind: 'approval', at: 2, approvalId: 'a', title: null, taskTitle: 'x', decision: null, by: 'person', reason: null }],
    }
    const titles = dispatchTitles(dock)
    expect(titles.get('ctx_a')).toBe('Do dock')
    expect(titles.get('ctx_b')).toBe('Da linha do tempo')
    expect(titles.size).toBe(2)
  })

  it('sem dock devolve um mapa vazio', () => {
    expect(dispatchTitles(undefined).size).toBe(0)
  })
})

describe('rótulo do turno que começa com correio', () => {
  it('usa o remetente (pelo título da Task), a palavra do tipo e o assunto da primeira mensagem', () => {
    const label = mailTurnLabel([message()], (id) => (id === 'ctx_1' ? 'Migrar o banco' : undefined))
    expect(label).toBe('Migrar o banco · Relato · Terminei')
  })

  it('sem título conhecido usa o id; do coordenador diz "Coordenador"', () => {
    expect(mailTurnLabel([message()], () => undefined)).toBe('ctx_1 · Relato · Terminei')
    expect(mailTurnLabel([message({ from: 'run:r1', type: 'question', subject: 'Posso?' })], () => undefined)).toBe('Coordenador · Pergunta · Posso?')
  })

  it('sem mensagens devolve null', () => {
    expect(mailTurnLabel([], () => undefined)).toBeNull()
  })
})
