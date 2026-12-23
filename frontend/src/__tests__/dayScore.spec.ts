import { describe, expect, it } from 'vitest'
import { dayScore, dayStart, placeOf } from '../dayScore'
import { makeSession } from '../test/factories'

const at = (h: number, m = 0) => new Date(2026, 10, 12, h, m).getTime() / 1000
const NOW = at(15, 30)

describe('pauta do dia', () => {
  it('fica só com as conversas que se moveram hoje, as que esperam você primeiro e as que rodam depois', () => {
    const score = dayScore([
      makeSession({ session_id: 'ontem', created_at: at(9) - 86400, last_activity_at: at(9) - 86400, display_state: 'finished' }),
      makeSession({ session_id: 'parada', created_at: at(9), last_activity_at: at(14), display_state: 'finished' }),
      makeSession({ session_id: 'roda', created_at: at(10), last_activity_at: at(11), display_state: 'running' }),
      makeSession({ session_id: 'espera', created_at: at(8, 20), last_activity_at: at(13), display_state: 'waiting', unread: true }),
      makeSession({ session_id: 'descartada', created_at: at(9), last_activity_at: at(12), mark: 'discarded' }),
    ], [], NOW)
    expect(score.lines.map((l) => l.session.session_id)).toEqual(['espera', 'roda', 'parada'])
    expect(score.lines.map((l) => l.kind)).toEqual(['needs-you', 'working', 'rest'])
  })

  it('a linha vai da abertura à última atividade; a que roda chega até agora', () => {
    const [run, rest] = dayScore([
      makeSession({ session_id: 'a', created_at: at(10), last_activity_at: at(11), display_state: 'finished' }),
      makeSession({ session_id: 'b', created_at: at(12), last_activity_at: at(13), display_state: 'running' }),
    ], [], NOW).lines
    expect([run!.from, run!.to]).toEqual([at(12), NOW])
    expect([rest!.from, rest!.to]).toEqual([at(10), at(11)])
  })

  it('a conversa aberta antes de hoje não inventa um começo', () => {
    const score = dayScore([makeSession({ session_id: 'a', created_at: at(10) - 86400, last_activity_at: at(11), display_state: 'finished' })], [], NOW)
    expect(score.lines[0]!.from).toBeNull()
  })

  it('cada entrega é uma nota na hora dela, e as de outra conversa ficam fora', () => {
    const score = dayScore(
      [makeSession({ session_id: 'a', created_at: at(9), last_activity_at: at(10), display_state: 'finished' })],
      [{ session_id: 'a', finished_at: at(12) }, { session_id: 'a', finished_at: at(11) }, { session_id: null, finished_at: at(11) }],
      NOW,
    )
    expect(score.lines[0]!.notes).toEqual([at(11), at(12)])
    expect(score.lines[0]!.to).toBe(at(12))
  })

  it('o relógio começa numa hora redonda, tem no máximo nove marcas e pelo menos uma hora', () => {
    const score = dayScore([makeSession({ session_id: 'a', created_at: at(8, 20), last_activity_at: at(9), display_state: 'finished' })], [], NOW)
    expect(score.start).toBe(at(8))
    expect(score.ticks.length).toBeLessThanOrEqual(9)
    const early = dayScore([], [], at(0, 5))
    expect(early.start).toBe(dayStart(NOW))
    expect(dayScore([], [], NOW).start).toBeLessThanOrEqual(NOW - 3600)
  })

  it('põe um momento no relógio de 0 a 100', () => {
    expect(placeOf({ start: 0, end: 200 }, 50)).toBe(25)
    expect(placeOf({ start: 0, end: 200 }, 900)).toBe(100)
  })
})
