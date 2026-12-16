import { describe, expect, it } from 'vitest'
import * as texts from '../textsTidyNote'
import { HISTORY_AUTHOR_TIDY_UP } from '../textsSoul'

// The literals of the appendix `2026-12-16-orca-parte-4d-textos.md`, section 5.
describe('textsTidyNote (TX 5)', () => {
  it('linha da arrumação no Home Chat', () => {
    expect(texts.TIDY_NOTE_LEAD).toBe('Memória arrumada')
    expect(texts.TIDY_NOTE_CHANGES).toBe('{count} mudanças')
    expect(texts.TIDY_NOTE_CHANGES_ONE).toBe('1 mudança')
    expect(texts.TIDY_NOTE_REVIEW).toBe('Revisar {count} mudanças')
    expect(texts.TIDY_NOTE_REVIEW_ONE).toBe('Revisar 1 mudança')
  })

  it('autor da arrumação no Histórico', () => {
    expect(HISTORY_AUTHOR_TIDY_UP).toBe('Arrumação · Desfazer devolve todas as mudanças dela no MEMORY.md')
  })
})
