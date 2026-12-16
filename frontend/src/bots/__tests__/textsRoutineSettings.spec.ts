import { describe, expect, it } from 'vitest'
import * as texts from '../textsRoutineSettings'

// The literals of the appendix `2026-12-16-orca-parte-4d-textos.md`, section 4.
describe('textsRoutineSettings (TX 4)', () => {
  it('grupo', () => {
    expect(texts.SCHEDULE_GROUP).toBe('Agenda')
  })

  it('Look around', () => {
    expect(texts.LOOK_LINE).toBe('{every} · olhou {when}')
    expect(texts.LOOK_ABOUT).toBe('Lê os seus projetos e o GitHub pelo gh para sugerir próximos passos. Só lê; não pode postar nem mudar arquivos.')
    expect(texts.LOOK_HOW_OFTEN).toBe('Com que frequência')
    expect(texts.LOOK_PLAN_NOTE).toBe('Cada olhada usa o seu plano do Claude, como uma conversa curta.')
    expect(texts.LOOK_WEEKDAYS).toBe('Só em dias úteis')
    expect(texts.LOOK_FOCUS).toBe('Procurar por')
    expect(texts.LOOK_FOCUS_PLACEHOLDER).toBe('PRs esperando por mim, itens parados, issues desta semana')
    expect(texts.LOOK_FOCUS_HELP).toBe('Opcional. Deixe vazio para procurar qualquer coisa que espere por você.')
    expect(texts.LOOK_LAST).toBe('Última olhada')
    expect(texts.LOOK_LAST_LINE).toBe('{when} · levou {minutes} min · {count} sugestões')
    expect(texts.LOOK_LAST_LINE_ONE).toBe('{when} · levou {minutes} min · 1 sugestão')
    expect(texts.LOOK_FIRST_AT).toBe('Primeira olhada: {time}')
    expect(texts.LOOK_FIRST_LATER).toBe('A primeira olhada vem algumas horas depois da sua primeira conversa.')
  })

  it('manutenção da memória', () => {
    expect(texts.TIDY_ABOUT).toBe('Junta repetições, marca fatos que mudaram, guarda detalhes em arquivos de tópico e move linhas antigas para memory/archive.md. Só muda os arquivos de memória; não pode postar nem mexer nos projetos.')
    expect(texts.TIDY_TURNED_OFF_LINE).toBe('Desligada depois de {count} arrumações seguidas com falha. Última: {error}')
    expect(texts.TIDY_HOW_OFTEN).toBe('Com que frequência')
    expect(texts.TIDY_HELP).toBe('Se este computador estiver dormindo nessa hora, ela roda assim que ele acordar. Só depois de noites com conversas novas. Cada arrumação usa o seu plano do Claude, como uma conversa curta.')
    expect(texts.TIDY_LAST).toBe('Última arrumação')
    expect(texts.TIDY_LAST_LINE).toBe('{when} · levou {minutes} min · {count} mudanças')
    expect(texts.TIDY_LAST_LINE_ONE).toBe('{when} · levou {minutes} min · 1 mudança')
    expect(texts.TIDY_REVIEW).toBe('Revisar')
    expect(texts.TIDY_NOT_YET).toBe('Ainda não. A primeira vem depois de uma noite com conversas novas.')
  })

  it('revisão da última arrumação', () => {
    expect(texts.REVIEW_TITLE_NIGHT).toBe('Arrumação desta noite')
    expect(texts.REVIEW_TITLE).toBe('Última arrumação')
    expect(texts.REVIEW_SUBTITLE).toBe('{date} · leu {count} conversas · levou {minutes} min')
    expect(texts.REVIEW_SUBTITLE_ONE).toBe('{date} · leu 1 conversa · levou {minutes} min')
    expect(texts.REVIEW_LEARNED).toBe('Aprendido nas conversas')
    expect(texts.REVIEW_TIDIED).toBe('Arrumado')
    expect(texts.REVIEW_MERGED).toBe('Juntou {count} linhas repetidas')
    expect(texts.REVIEW_MERGED_ONE).toBe('Juntou 1 linha repetida')
    expect(texts.REVIEW_REPLACED).toBe('Marcou como substituído: {fact}')
    expect(texts.REVIEW_FILED).toBe('Guardou {count} linhas em memory/{topic}.md')
    expect(texts.REVIEW_FILED_ONE).toBe('Guardou 1 linha em memory/{topic}.md')
    expect(texts.REVIEW_MOVED).toBe('Moveu {count} linhas antigas para memory/archive.md')
    expect(texts.REVIEW_MOVED_ONE).toBe('Moveu 1 linha antiga para memory/archive.md')
    expect(texts.REVIEW_UNDO_NOTE).toBe('Desfazer devolve o MEMORY.md ao que era antes desta arrumação, tudo de uma vez. As cópias nos arquivos de tópico e no arquivo morto ficam.')
    expect(texts.REVIEW_UNDONE).toBe('Desfeito: o MEMORY.md voltou ao que era antes desta arrumação.')
    expect(texts.REVIEW_UNDO).toBe('Desfazer arrumação')
    expect(texts.REVIEW_OPEN_HISTORY).toBe('Abrir o histórico')
    expect(texts.REVIEW_DONE).toBe('Concluído')
    expect(texts.REVIEW_UNDO_FAILED).toBe('Não foi possível desfazer a arrumação.')
  })
  it('tem todas as constantes do apêndice, sem texto de falha do "Arrumar agora"', () => {
    expect(Object.keys(texts)).not.toContain('TIDY_NOW_FAILED')
    expect(Object.keys(texts)).toHaveLength(42)
  })

})
