import { describe, expect, it } from 'vitest'
import { COLORS, DEFAULT_COLOR, MASCOTS, PICKABLE_MASCOTS, colorName, mascotUrl } from '../mascots'

describe('mascotes e cores', () => {
  it('os 20 mascotes têm figura, e S2 não se escolhe mais', () => {
    expect(MASCOTS).toHaveLength(20)
    for (const id of MASCOTS) expect(mascotUrl(id), id).toMatch(/\.svg/)
    expect(PICKABLE_MASCOTS).toHaveLength(19)
    expect(PICKABLE_MASCOTS).not.toContain('S2')
  })

  it('as 11 cores têm nome, e a cor padrão é a primeira', () => {
    expect(COLORS).toHaveLength(11)
    expect(COLORS[0]).toBe(DEFAULT_COLOR)
    expect(COLORS.map(colorName)).toEqual(['Céu', 'Branco', 'Lavanda', 'Rosa', 'Pêssego', 'Manteiga', 'Sálvia', 'Menta', 'Ardósia', 'Grafite', 'Tinta'])
  })

  it('um mascote desconhecido não tem figura, e uma cor fora da paleta mostra o próprio valor', () => {
    expect(mascotUrl('ZZ')).toBe('')
    expect(colorName('#123456')).toBe('#123456')
  })
})
