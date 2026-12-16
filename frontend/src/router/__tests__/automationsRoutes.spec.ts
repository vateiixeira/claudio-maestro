import { describe, expect, it } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import { automationRunRoute, automationRunsRoute, automationsRoute } from '../../automations/routes'
import { createAppRouter } from '..'

const router = () => createAppRouter(createMemoryHistory())

describe('rotas das automações', () => {
  it('a lista fica em /automacoes e leva o filtro e a automação na query', () => {
    expect(router().resolve(automationsRoute()).href).toBe('/automacoes')
    expect(router().resolve(automationsRoute({ bot: 'b1', automation: 'a1' })).href).toBe('/automacoes?bot=b1&automation=a1')
  })

  it('o histórico e o run de uma automação têm o seu endereço', () => {
    expect(router().resolve(automationRunsRoute('a1')).href).toBe('/automacoes/a1/runs')
    expect(router().resolve(automationRunRoute('r1')).href).toBe('/automacoes/runs/r1')
  })

  it('os endereços levam de volta à rota certa, com os parâmetros', () => {
    const app = router()
    expect(app.resolve('/automacoes/a1/runs')).toMatchObject({ name: 'automation-runs', params: { id: 'a1' } })
    expect(app.resolve('/automacoes/runs/r1')).toMatchObject({ name: 'automation-run', params: { runId: 'r1' } })
    expect(app.resolve('/automacoes?bot=b1')).toMatchObject({ name: 'automations', query: { bot: 'b1' } })
  })
})
