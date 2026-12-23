import { beforeEach, describe, expect, it } from 'vitest'
import { AGENTS, agentIdentity, CREATIONS, ORIGINS, WORK, workOf } from '../identity'
import { PROJECT_EMOJIS, projectEmojis, reloadProjectEmojis, setProjectEmoji } from '../projectIdentity'

beforeEach(() => { localStorage.clear(); reloadProjectEmojis() })

describe('identidade das categorias', () => {
  it('nenhum emoji serve a duas categorias', () => {
    const all = [...Object.values(AGENTS), ...Object.values(WORK), ...Object.values(ORIGINS)].map((i) => i.emoji)
    expect(new Set(all).size).toBe(all.length)
  })

  it('nenhuma usa a cor de agir, de esperar a pessoa ou de rodar', () => {
    for (const { color, name } of [...Object.values(AGENTS), ...Object.values(WORK), ...Object.values(ORIGINS), ...Object.values(CREATIONS)]) {
      expect(color, name).not.toMatch(/--color-(primary|secondary|ok|diff)/)
    }
  })

  it('reconhece o tipo de trabalho pela ferramenta', () => {
    expect(workOf('Bash')).toBe('command')
    expect(workOf('mcp__figma__get')).toBe('connector')
    expect(workOf('Desconhecida')).toBe('other')
    expect(agentIdentity('codex').name).toBe('Codex')
    expect(agentIdentity(null).name).toBe('Claude')
  })
})

describe('emoji dos projetos', () => {
  const projects = [{ id: 1, name: 'loja' }, { id: 2, name: 'outra loja' }, { id: 3, name: 'xyz' }]

  it('não repete entre projetos nem usa o de uma categoria', () => {
    const map = projectEmojis(projects)
    expect(map.get(1)).toBe('🛒')
    expect(new Set(map.values()).size).toBe(3)
    const categories = new Set([...Object.values(AGENTS), ...Object.values(WORK), ...Object.values(ORIGINS)].map((i) => i.emoji as string))
    expect(PROJECT_EMOJIS.filter((e) => categories.has(e))).toEqual([])
  })

  it('a escolha da pessoa vale, é guardada, e o projeto sugerido cede', () => {
    setProjectEmoji(3, '🛒')
    reloadProjectEmojis()
    const map = projectEmojis(projects)
    expect(map.get(3)).toBe('🛒')
    expect(map.get(1)).not.toBe('🛒')
    setProjectEmoji(3, null)
    expect(projectEmojis(projects).get(1)).toBe('🛒')
  })
})
