import { describe, expect, it } from 'vitest'
import { botSearch } from '../botSearch'
import { makeBot } from '../../test/factories'

const ana = makeBot({ id: 'a', name: 'Ana Souza', description: 'Cuida das finanças da casa' })
const caio = makeBot({ id: 'c', name: 'Caio', description: 'Revisa código e escreve testes' })
const nina = makeBot({ id: 'n', name: 'Nina', description: null })
const bots = [ana, caio, nina]

describe('botSearch', () => {
  it('sem busca devolve todos, na mesma ordem', () => {
    expect(botSearch(bots, '')).toEqual(bots)
    expect(botSearch(bots, '   ')).toEqual(bots)
  })

  it('casa pelo começo de uma palavra do nome', () => {
    expect(botSearch(bots, 'an')).toEqual([ana])
    expect(botSearch(bots, 'sou')).toEqual([ana])
  })

  it('casa pelo começo de uma palavra da descrição', () => {
    expect(botSearch(bots, 'finan')).toEqual([ana])
    expect(botSearch(bots, 'codi')).toEqual([caio])
  })

  it('não casa no meio da palavra', () => {
    expect(botSearch(bots, 'nanças')).toEqual([])
    expect(botSearch(bots, 'aio')).toEqual([])
  })

  it('cada palavra da busca precisa casar, em qualquer ordem', () => {
    expect(botSearch(bots, 'finanças ana')).toEqual([ana])
    expect(botSearch(bots, 'ana codigo')).toEqual([])
    expect(botSearch(bots, 'testes revisa')).toEqual([caio])
  })

  it('as palavras podem casar uma no nome e outra na descrição', () => {
    expect(botSearch(bots, 'caio testes')).toEqual([caio])
  })

  it('ignora maiúsculas e acentos, na busca e no texto', () => {
    expect(botSearch(bots, 'FINANCAS')).toEqual([ana])
    expect(botSearch(bots, 'código')).toEqual([caio])
    expect(botSearch(bots, 'codigo')).toEqual([caio])
  })

  it('um bot sem descrição casa só pelo nome', () => {
    expect(botSearch(bots, 'nin')).toEqual([nina])
  })
})
