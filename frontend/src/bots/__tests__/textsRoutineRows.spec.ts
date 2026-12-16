import { describe, expect, it } from 'vitest'
import * as texts from '../textsRoutineRows'

// The literals of the appendix `2026-12-16-orca-parte-4d-textos.md`, section 3.
describe('textsRoutineRows (TX 3)', () => {
  it('os textos das linhas das rotinas', () => {
    expect(texts.ROW_DUE_NOW).toBe('Na hora de olhar')
    expect(texts.ROW_RUNS_EVERY).toBe('Roda {every}')
    expect(texts.ROW_LOOK_FIRST).toBe('Depois da sua primeira conversa · depois, {every}')
    expect(texts.LOOK_SETTINGS).toBe('Configurações do Look around')
    expect(texts.TIDY_SETTINGS).toBe('Configurações da arrumação')
  })

  it('não tem constante fora do apêndice', () => {
    expect(Object.keys(texts).sort()).toEqual(['LOOK_SETTINGS', 'ROW_DUE_NOW', 'ROW_LOOK_FIRST', 'ROW_RUNS_EVERY', 'TIDY_SETTINGS'])
  })
})
