import { describe, expect, it } from 'vitest'
import * as texts from '../textsRoutines'

// The literals of the appendix `2026-12-16-orca-parte-4d-textos.md`, section 1.
describe('textsRoutines (TX 1)', () => {
  it('nomes das rotinas e estado desligado', () => {
    expect(texts.LOOK_AROUND).toBe('Look around')
    expect(texts.TIDY_MEMORY).toBe('Arrumar memória')
    expect(texts.MEMORY_UPKEEP).toBe('Manutenção da memória')
    expect(texts.ROUTINE_OFF).toBe('Desligado')
  })

  it('botões e estados', () => {
    expect(texts.LOOK_NOW).toBe('Olhar agora')
    expect(texts.LOOKING).toBe('Olhando…')
    expect(texts.TIDY_NOW).toBe('Arrumar agora')
    expect(texts.TIDYING).toBe('Arrumando…')
    expect(texts.MAESTRO_MUST_RUN).toBe('O Maestro precisa estar rodando neste computador.')
  })

  it('quando olhou', () => {
    expect(texts.LOOKED_AT).toBe('Olhou {time}')
    expect(texts.LOOKED_YESTERDAY).toBe('Olhou ontem {time}')
    expect(texts.LOOKED_ON).toBe('Olhou {date}')
  })

  it('rótulos dos presets do Look around', () => {
    expect(texts.LOOK_EVERY_LABELS).toEqual({
      'every-4h': 'A cada 4 horas, das 8h às 20h',
      'every-2h': 'A cada 2 horas, das 8h às 20h',
      'twice-daily': 'Duas vezes por dia, às 8h e às 13h',
      mornings: 'Toda manhã, às 8h',
    })
    expect(texts.LOOK_EVERY_SHORT).toEqual({
      'every-4h': 'A cada 4h',
      'every-2h': 'A cada 2h',
      'twice-daily': 'Duas vezes por dia',
      mornings: 'Manhãs',
    })
    expect(texts.EVERY_TEXT).toEqual({
      'every-4h': 'das 8h às 20h, a cada 4 horas',
      'every-2h': 'das 8h às 20h, a cada 2 horas',
      'twice-daily': 'duas vezes por dia, às 8h e às 13h',
      mornings: 'toda manhã, às 8h',
    })
    expect(texts.EVERY_WEEKDAYS).toBe('dias úteis, {schedule}')
  })

  it('arrumação', () => {
    expect(texts.TIDY_EVERY_LABELS).toEqual({
      night: 'Toda noite, depois das 3h',
      week: 'Uma vez por semana, depois das 3h',
    })
    expect(texts.TIDY_EVERY_SHORT).toEqual({ night: 'Toda noite', week: 'Toda semana' })
    expect(texts.TIDY_LINE_NIGHT).toBe('Toda noite depois das 3h, ou assim que este computador acordar')
    expect(texts.TIDY_LINE_WEEK).toBe('Uma vez por semana depois das 3h, ou assim que este computador acordar')
    expect(texts.TIDY_LAST_SUFFIX).toBe(' · última arrumação {when}')
    expect(texts.TIDY_WHEN_TODAY).toBe('hoje')
    expect(texts.TIDY_WHEN_YESTERDAY).toBe('ontem')
  })
})
