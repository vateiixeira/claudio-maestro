import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

beforeEach(() => { localStorage.clear(); vi.resetModules() })
afterEach(() => vi.restoreAllMocks())

describe('estado recolhido do menu', () => {
  it('começa aberto, guarda e relê', async () => {
    const first = await import('../sidebarCollapse')
    expect(first.isCollapsed('project', 1)).toBe(false)
    first.setCollapsed('project', 1, true)
    first.setCollapsed('group', 7, true)
    vi.resetModules()
    const again = await import('../sidebarCollapse')
    expect(again.isCollapsed('project', 1)).toBe(true)
    expect(again.isCollapsed('group', 7)).toBe(true)
    again.setCollapsed('group', 7, false)
    expect(again.isCollapsed('group', 7)).toBe(false)
  })

  it('funciona com o localStorage quebrado', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('x') })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('x') })
    const mod = await import('../sidebarCollapse')
    expect(mod.isCollapsed('project', 1)).toBe(false)
    mod.setCollapsed('project', 1, true)
    expect(mod.isCollapsed('project', 1)).toBe(true)
  })

  it('ignora conteúdo inválido', async () => {
    localStorage.setItem('maestro:sidebar-collapsed', '{"project":"x"}')
    const mod = await import('../sidebarCollapse')
    expect(mod.isCollapsed('project', 1)).toBe(false)
  })

  it('guarda e relê seções recolhidas pelo nome', async () => {
    const first = await import('../sidebarCollapse')
    expect(first.isSectionCollapsed('review')).toBe(false)
    first.setSectionCollapsed('review', true)
    vi.resetModules()
    const again = await import('../sidebarCollapse')
    expect(again.isSectionCollapsed('review')).toBe(true)
    expect(again.isCollapsed('project', 1)).toBe(false)
    again.setSectionCollapsed('review', false)
    expect(again.isSectionCollapsed('review')).toBe(false)
  })

  it('seção recolhida funciona com o localStorage quebrado', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('x') })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('x') })
    const mod = await import('../sidebarCollapse')
    expect(mod.isSectionCollapsed('review')).toBe(false)
    mod.setSectionCollapsed('review', true)
    expect(mod.isSectionCollapsed('review')).toBe(true)
  })

  it('ignora seções inválidas e mantém o formato antigo', async () => {
    localStorage.setItem('maestro:sidebar-collapsed', '{"project":[1],"section":[3,"review",null]}')
    const mod = await import('../sidebarCollapse')
    expect(mod.isCollapsed('project', 1)).toBe(true)
    expect(mod.isSectionCollapsed('review')).toBe(true)
    localStorage.setItem('maestro:sidebar-collapsed', '{"project":[2]}')
    vi.resetModules()
    const old = await import('../sidebarCollapse')
    expect(old.isCollapsed('project', 2)).toBe(true)
    expect(old.isSectionCollapsed('review')).toBe(false)
  })

  it('seção que começa recolhida lembra quando foi aberta', async () => {
    const mod = await import('../sidebarCollapse')
    expect(mod.isSectionOpened('later')).toBe(false)
    mod.setSectionOpened('later', true)
    expect(mod.isSectionOpened('later')).toBe(true)
    mod.setSectionOpened('later', false)
    expect(mod.isSectionOpened('later')).toBe(false)
  })

  it('guarda e relê os bots desdobrados, que começam dobrados', async () => {
    const first = await import('../sidebarCollapse')
    expect(first.isBotUnfolded('b1')).toBe(false)
    first.setBotUnfolded('b1', true)
    first.setBotUnfolded('b2', true)
    vi.resetModules()
    const again = await import('../sidebarCollapse')
    expect(again.isBotUnfolded('b1')).toBe(true)
    expect(again.isCollapsed('bot', 'b2')).toBe(true)
    again.setBotUnfolded('b1', false)
    expect(again.isBotUnfolded('b1')).toBe(false)
    expect(again.isBotUnfolded('b2')).toBe(true)
  })

  it('os bots desdobrados não mexem em projetos nem em grupos', async () => {
    const mod = await import('../sidebarCollapse')
    mod.setBotUnfolded('7', true)
    expect(mod.isCollapsed('project', 7)).toBe(false)
    expect(mod.isCollapsed('group', 7)).toBe(false)
  })

  it('ignora bots inválidos guardados', async () => {
    localStorage.setItem('maestro:sidebar-collapsed', '{"bot":[1,"b3",null]}')
    const mod = await import('../sidebarCollapse')
    expect(mod.isBotUnfolded('b3')).toBe(true)
    expect(mod.collapsed.value.bot).toEqual(['b3'])
  })
})
