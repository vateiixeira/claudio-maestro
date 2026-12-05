import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import Collapse from '../Collapse.vue'

const mountCollapse = (open: boolean, stubTransition = true) =>
  mount(Collapse, {
    props: { open },
    slots: { default: '<p data-test="inside"><button data-test="inner-button">dentro</button></p>' },
    global: { stubs: { transition: stubTransition } },
  })

describe('Collapse', () => {
  it('fechado não monta o conteúdo, então nada dele recebe foco', () => {
    const w = mountCollapse(false)
    expect(w.find('[data-test="inside"]').exists()).toBe(false)
  })

  it('aberto monta o conteúdo num wrapper de grid', () => {
    const w = mountCollapse(true)
    expect(w.find('[data-test="inside"]').exists()).toBe(true)
    const grid = w.find('.collapse-grid')
    expect(grid.exists()).toBe(true)
    expect(grid.find('.collapse-inner [data-test="inside"]').exists()).toBe(true)
  })

  it('abre e fecha com o conteúdo montado só enquanto aberto', async () => {
    const w = mountCollapse(false)
    await w.setProps({ open: true })
    expect(w.find('[data-test="inside"]').exists()).toBe(true)
    await w.setProps({ open: false })
    expect(w.find('[data-test="inside"]').exists()).toBe(false)
  })

  it('durante a saída o conteúdo fica inerte, para o Tab não entrar nele', async () => {
    const w = mountCollapse(true, false)
    const grid = w.find('.collapse-grid').element
    await w.setProps({ open: false })
    // Whether it is still leaving or already gone, the element was locked as soon as it began to leave.
    expect(grid.hasAttribute('inert')).toBe(true)
  })
})

describe('Collapse: animação', () => {
  const source = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), '../Collapse.vue'), 'utf8')

  it('usa opacity e transform, sem animar a grade e recalcular layout a cada quadro', () => {
    expect(source).toMatch(/transition:\s*opacity var\(--motion-enter\)[\s\S]*transform var\(--motion-enter\)/)
    expect(source).toMatch(/\.collapse-enter-from,[\s\S]*opacity:\s*0;\s*transform:\s*translateY\(-4px\)/)
    expect(source).not.toMatch(/transition:\s*grid-template-rows/)
  })
})

// jsdom does no layout, so the rule that keeps long rows from stretching the block is checked in the source:
// the grid's single column must be `minmax(0, 1fr)`, or its `auto` track grows to the content's width and
// nothing inside (a truncated description, a chip) ever gets narrower than that.
describe('Collapse: largura', () => {
  const source = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), '../Collapse.vue'), 'utf8')
  const rule = (selector: string) => new RegExp(`${selector.replace('.', '\\.')}\\s*\\{([^}]*)\\}`).exec(source)?.[1] ?? ''

  it('a coluna da grade é minmax(0, 1fr), para o conteúdo poder encolher', () => {
    expect(rule('.collapse-grid')).toMatch(/grid-template-columns:\s*minmax\(0,\s*1fr\)/)
  })

  it('o conteúdo pode ficar mais estreito que o seu tamanho natural', () => {
    expect(rule('.collapse-inner')).toMatch(/min-width:\s*0/)
  })
})
