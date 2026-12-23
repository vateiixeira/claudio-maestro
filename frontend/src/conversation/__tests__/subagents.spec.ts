import { describe, expect, it } from 'vitest'
import { agentStatus, buildItemTree, deriveSubagents, subagentClock, stripSubagents, summarizeSubagents, waitingText } from '../subagents'
import { AGENT_TOOLS } from '../turns'
import type { ConversationItem, Subagent, ToolItem } from '../../types/conversation'

const sub = (status: Subagent['status'], extra: Partial<Subagent> = {}): Subagent => ({
  task_id: 't', subagent_type: 'reviewer', description: 'Revisar', status, last_activity: null, usage: null, summary: null, ...extra,
})
const agent = (id: string, status: Subagent['status'] | null, extra: Partial<ToolItem> = {}): ToolItem => ({
  type: 'tool', id, tool_use_id: `tu-${id}`, name: 'Agent', input: { subagent_type: 'reviewer', description: `desc ${id}` },
  result: null, streaming: false, parent_tool_use_id: null, subagent: status ? sub(status, { description: `desc ${id}` }) : null, ...extra,
})
const tool = (id: string, name: string, input: Record<string, unknown>, parent: string | null): ToolItem => ({
  type: 'tool', id, tool_use_id: `tu-${id}`, name, input, result: null, streaming: false, parent_tool_use_id: parent,
})
const user = (id: string): ConversationItem => ({ type: 'user', id, text: id })

describe('agentStatus', () => {
  it('usa o estado do subagente quando existe', () => {
    expect(agentStatus(agent('a', 'stopped'), true)).toBe('stopped')
  })
  it('sem subagente: erro, concluído ou rodando conforme o resultado e a sessão', () => {
    const base = agent('a', null)
    expect(agentStatus({ ...base, result: { content: 'x', is_error: true, details: null } }, true)).toBe('failed')
    expect(agentStatus({ ...base, result: { content: 'x', is_error: false, details: null } }, true)).toBe('completed')
    expect(agentStatus(base, false)).toBe('completed')
    expect(agentStatus(base, true)).toBe('running')
  })
})

describe('deriveSubagents', () => {
  it('reconhece a atividade nativa de subagente do Codex como agente', () => {
    const codexAgent = { ...agent('codex-1', 'running'), name: 'Codex: subagente' }
    expect(AGENT_TOOLS.has(codexAgent.name)).toBe(true)
    expect(deriveSubagents([user('u'), codexAgent], true)[0]).toMatchObject({
      id: 'codex-1', kind: 'reviewer', status: 'running',
    })
  })

  it('não conta esperas antigas do Codex na faixa de subagentes', () => {
    const wait = tool('wait', 'Codex: subagente', { tool: 'wait' }, null)
    expect(deriveSubagents([user('u'), wait], true)).toEqual([])
  })

  it('lista tipo, descrição e estado', () => {
    const [entry] = deriveSubagents([user('u'), agent('a', 'running')], true)
    expect(entry).toMatchObject({ id: 'a', kind: 'reviewer', description: 'desc a', status: 'running' })
  })

  it('leva o início e a última atividade do subagente; sem dado, null', () => {
    const timed = agent('a', 'running', { subagent: sub('running', { started_at: 1000, last_activity_at: 1200 }) })
    const [withTimes, without] = deriveSubagents([user('u'), timed, agent('b', 'running')], true)
    expect(withTimes).toMatchObject({ startedAt: 1000, lastActivityAt: 1200 })
    expect(without).toMatchObject({ startedAt: null, lastActivityAt: null })
  })

  it('leva o modelo do subagente; sem dado, null', () => {
    const modeled = agent('a', 'running', { subagent: sub('running', { model: 'claude-sonnet-5-5' }) })
    const [withModel, without] = deriveSubagents([user('u'), modeled, agent('b', 'running')], true)
    expect(withModel!.model).toBe('claude-sonnet-5-5')
    expect(without!.model).toBeNull()
  })

  it('sem o objeto do subagente, usa o modelo pedido na chamada', () => {
    const asked = agent('a', null, { input: { subagent_type: 'reviewer', description: 'x', model: 'haiku' } })
    expect(deriveSubagents([user('u'), asked], true)[0]!.model).toBe('haiku')
  })

  it.each(['inherit', 'INHERIT', ''])('o modelo "%s" da chamada não vira chip', (value) => {
    const asked = agent('a', null, { input: { subagent_type: 'reviewer', description: 'x', model: value } })
    expect(deriveSubagents([user('u'), asked], true)[0]!.model).toBeNull()
  })

  it('comando em background não tem modelo nem tempo', () => {
    const bg: ToolItem = {
      type: 'tool', id: 'c', tool_use_id: 'tu-c', name: 'Bash', input: { command: 'sleep 9', run_in_background: true },
      result: null, streaming: false, parent_tool_use_id: null, background: { task_id: 't', status: 'running', summary: null },
    }
    expect(deriveSubagents([user('u'), bg], true)[0]).toMatchObject({ type: 'command', model: null })
  })

  it('comando em background não tem tempo', () => {
    const bg: ToolItem = {
      type: 'tool', id: 'c', tool_use_id: 'tu-c', name: 'Bash', input: { command: 'sleep 9', run_in_background: true },
      result: null, streaming: false, parent_tool_use_id: null, background: { task_id: 't', status: 'running', summary: null },
    }
    expect(deriveSubagents([user('u'), bg], true)[0]).toMatchObject({ type: 'command', startedAt: null, lastActivityAt: null })
  })

  it('última ação: a ferramenta mais recente dentro do cartão, com alvo curto', () => {
    const items = [
      user('u'),
      agent('a', 'running'),
      tool('r', 'Read', { file_path: '/home/vi/dev/projeto/src/app.py' }, 'tu-a'),
      tool('g', 'Grep', { pattern: 'TODO', path: 'src' }, 'tu-a'),
    ]
    expect(deriveSubagents(items, true)[0]!.lastAction).toBe('Grep TODO')
    expect(deriveSubagents(items.slice(0, 3), true)[0]!.lastAction).toBe('Read app.py')
  })

  it('a última ação vem também de subagentes aninhados', () => {
    const items = [
      user('u'),
      agent('a', 'running'),
      agent('b', 'running', { parent_tool_use_id: 'tu-a' }),
      tool('c', 'Bash', { command: 'pytest -q\necho fim' }, 'tu-b'),
    ]
    const entries = deriveSubagents(items, true)
    expect(entries.map((e) => e.id)).toEqual(['a', 'b'])
    expect(entries[0]!.lastAction).toBe('Bash pytest -q')
    expect(entries[1]!.lastAction).toBe('Bash pytest -q')
  })

  it('alvo longo é encurtado', () => {
    const items = [user('u'), agent('a', 'running'), tool('c', 'Bash', { command: 'x'.repeat(200) }, 'tu-a')]
    const action = deriveSubagents(items, true)[0]!.lastAction
    expect(action.length).toBeLessThanOrEqual(70)
    expect(action.endsWith('…')).toBe(true)
  })

  it('sem ações filhas usa a atividade que o backend informou', () => {
    const item = agent('a', 'running')
    item.subagent = sub('running', { last_activity: 'Read' })
    expect(deriveSubagents([user('u'), item], true)[0]!.lastAction).toBe('Read')
    expect(deriveSubagents([user('u'), agent('b', 'running')], true)[0]!.lastAction).toBe('')
  })

  it('conjunto atual: o turno corrente e os que ainda rodam de turnos anteriores', () => {
    const items = [
      user('u1'), agent('old-done', 'completed'), agent('old-run', 'running'),
      user('u2'), agent('new-done', 'completed'), agent('new-run', 'running'),
    ]
    expect(deriveSubagents(items, true).map((e) => e.id)).toEqual(['old-run', 'new-done', 'new-run'])
  })

  it('ignora ferramentas que não são subagentes', () => {
    expect(deriveSubagents([user('u'), tool('r', 'Read', {}, null)], true)).toEqual([])
  })
})

describe('stripSubagents', () => {
  it('some quando nenhum roda e mantém os terminados enquanto algum roda', () => {
    const done = deriveSubagents([user('u'), agent('a', 'completed'), agent('b', 'failed')], true)
    expect(stripSubagents(done)).toEqual([])
    const mixed = deriveSubagents([user('u'), agent('a', 'completed'), agent('b', 'running')], true)
    expect(stripSubagents(mixed).map((e) => e.id)).toEqual(['a', 'b'])
  })
})

describe('summarizeSubagents', () => {
  it('conta por estado, com concordância', () => {
    const items = [
      user('u'), agent('a', 'running'), agent('b', 'running'), agent('c', 'running'),
      agent('d', 'completed'), agent('e', 'completed'), agent('f', 'failed'), agent('g', 'stopped'),
    ]
    expect(summarizeSubagents(deriveSubagents(items, true))).toBe('3 rodando, 2 concluídos, 1 com erro, 1 parado')
    expect(summarizeSubagents(deriveSubagents([user('u'), agent('a', 'running'), agent('d', 'completed')], true))).toBe('1 rodando, 1 concluído')
  })
})

const bg = (id: string, status: 'running' | 'completed' | 'failed' | 'stopped' | null, input: Record<string, unknown> = {}, extra: Partial<ToolItem> = {}): ToolItem => ({
  type: 'tool', id, tool_use_id: `tu-${id}`, name: 'Bash',
  input: { command: `sleep ${id}`, run_in_background: true, ...input },
  result: null, streaming: false, parent_tool_use_id: null,
  background: status ? { task_id: `b-${id}`, status, summary: null } : null, ...extra,
})

describe('comandos Bash em background na lista', () => {
  it('entram com o rótulo "Comando", a descrição (ou o comando cortado) e o estado', () => {
    const entries = deriveSubagents([
      user('u'),
      bg('a', 'running', { description: 'Subir o servidor' }),
      bg('b', 'completed', { command: 'x'.repeat(200) }),
    ], true)
    expect(entries[0]).toMatchObject({ id: 'a', type: 'command', kind: 'Comando', description: 'Subir o servidor', status: 'running', lastAction: '' })
    expect(entries[1]!.status).toBe('completed')
    expect(entries[1]!.description.length).toBeLessThanOrEqual(60)
    expect(entries[1]!.description.endsWith('…')).toBe(true)
  })

  it('subagentes continuam com type "agent" e a ordem do histórico se mantém', () => {
    const entries = deriveSubagents([user('u'), agent('a', 'running'), bg('b', 'running'), agent('c', 'completed')], true)
    expect(entries.map((e) => [e.id, e.type])).toEqual([['a', 'agent'], ['b', 'command'], ['c', 'agent']])
  })

  it('mesma regra do conjunto atual: turno corrente e turnos anteriores só se ainda rodam', () => {
    const items = [
      user('u1'), bg('old-done', 'completed'), bg('old-run', 'running'), bg('old-failed', 'failed'),
      user('u2'), bg('new-done', 'completed'), bg('new-run', 'running'),
    ]
    expect(deriveSubagents(items, false).map((e) => e.id)).toEqual(['old-run', 'new-done', 'new-run'])
  })

  it('sem status ao vivo (histórico) e Bash comum não entram', () => {
    const items = [user('u'), bg('hist', null), bg('plain', null, { run_in_background: false }), bg('live', 'running')]
    expect(deriveSubagents(items, true).map((e) => e.id)).toEqual(['live'])
  })

  it('a faixa aparece enquanto um comando roda, e só ele basta', () => {
    expect(stripSubagents(deriveSubagents([user('u'), bg('a', 'running')], false)).map((e) => e.id)).toEqual(['a'])
    expect(stripSubagents(deriveSubagents([user('u'), bg('a', 'completed')], false))).toEqual([])
  })

  it('o resumo conta comandos e subagentes juntos', () => {
    expect(summarizeSubagents(deriveSubagents([user('u'), agent('a', 'running'), bg('b', 'running'), bg('c', 'completed')], true))).toBe('2 rodando, 1 concluído')
  })
})

describe('waitingText', () => {
  const run = (type: 'agent' | 'command') => ({ id: 'x', type, kind: '', description: '', status: 'running' as const, lastAction: '', startedAt: null, lastActivityAt: null })
  it('só comandos: singular e plural', () => {
    expect(waitingText([run('command')])).toBe('Aguardando 1 comando em segundo plano')
    expect(waitingText([run('command'), run('command')])).toBe('Aguardando 2 comandos em segundo plano')
  })
  it('só subagentes: singular e plural', () => {
    expect(waitingText([run('agent')])).toBe('Aguardando 1 ajudante em segundo plano')
    expect(waitingText([run('agent'), run('agent'), run('agent')])).toBe('Aguardando 3 ajudantes em segundo plano')
  })
  it('misturados viram "tarefas"', () => {
    expect(waitingText([run('agent'), run('command')])).toBe('Aguardando 2 tarefas em segundo plano')
  })
})

describe('subagentClock', () => {
  const entry = (status: 'running' | 'completed', startedAt: number, lastActivityAt: number | null) =>
    ({ id: 'a', type: 'agent', kind: 'reviewer', description: 'x', status, lastAction: '', startedAt, lastActivityAt }) as const
  it('no primeiro minuto de um subagente rodando mostra "<1 min", não "agora"', () => {
    expect(subagentClock(entry('running', 1000, 1010), 1030 * 1000)?.text).toBe('<1 min')
  })
  it('depois do primeiro minuto mostra os minutos', () => {
    expect(subagentClock(entry('running', 1000, 1100), 1190 * 1000)?.text).toBe('3 min')
  })
  it('um subagente que terminou em menos de um minuto também mostra "<1 min"', () => {
    expect(subagentClock(entry('completed', 1000, 1020), 5000 * 1000)?.text).toBe('<1 min')
  })
})

describe('buildItemTree', () => {
  const edit = (id: string, parent: string | null, name = 'Edit') => tool(id, name, { file_path: `/p/${id}.py` }, parent)
  const ids = (items: ConversationItem[]) => items.map((i) => i.id)

  it('promove as escritas de um subagente à linha de cima, na ordem em que chegaram, e as mantém no cartão', () => {
    const ag = agent('a', 'running')
    const items: ConversationItem[] = [
      user('u'), ag, edit('w1', 'tu-a', 'Write'), tool('r1', 'Read', { file_path: '/p/x' }, 'tu-a'), edit('e1', 'tu-a'), edit('m1', null, 'MultiEdit'),
    ]
    const tree = buildItemTree(items)
    expect(ids(tree.top)).toEqual(['u', 'a', 'w1', 'e1', 'm1'])
    expect(ids(tree.childrenOf('tu-a'))).toEqual(['w1', 'r1', 'e1'])
  })

  it('não promove comandos, leituras, buscas nem texto de subagente', () => {
    const items: ConversationItem[] = [
      agent('a', 'running'),
      tool('b1', 'Bash', { command: 'ls' }, 'tu-a'),
      tool('g1', 'Grep', { pattern: 'x' }, 'tu-a'),
      { type: 'text', id: 't1', text: 'oi', streaming: false, parent_tool_use_id: 'tu-a' },
    ]
    const tree = buildItemTree(items)
    expect(ids(tree.top)).toEqual(['a'])
    expect(ids(tree.childrenOf('tu-a'))).toEqual(['b1', 'g1', 't1'])
  })

  it('subagente dentro de subagente: a escrita vai ao topo e fica no cartão do pai imediato', () => {
    const outer = agent('o', 'running')
    const inner = tool('i', 'Agent', { subagent_type: 'coder', description: 'codar' }, 'tu-o')
    const items: ConversationItem[] = [outer, inner, edit('w', 'tu-i', 'Write')]
    const tree = buildItemTree(items)
    expect(ids(tree.top)).toEqual(['o', 'w'])
    expect(ids(tree.childrenOf('tu-o'))).toEqual(['i'])
    expect(ids(tree.childrenOf('tu-i'))).toEqual(['w'])
  })

  it('escrita cujo pai não existe continua no topo, sem duplicar', () => {
    const tree = buildItemTree([edit('w', 'tu-fantasma')])
    expect(ids(tree.top)).toEqual(['w'])
    expect(tree.childrenOf('tu-fantasma')).toEqual([])
  })

  it('arruma os pensamentos dentro do subagente como antes', () => {
    const t = (id: string, text: string): ConversationItem => ({ type: 'thinking', id, text, streaming: false, parent_tool_use_id: 'tu-a' })
    const tree = buildItemTree([agent('a', 'running'), t('t1', 'um'), t('t2', 'dois')])
    expect(tree.childrenOf('tu-a')).toHaveLength(1)
  })

  describe('originOf', () => {
    it('devolve o tipo do subagente de origem', () => {
      const ag = agent('a', 'running')
      const w = edit('w', 'tu-a', 'Write')
      expect(buildItemTree([ag, w]).originOf(w)).toBe('reviewer')
    })

    it('sem tipo no subagente, usa o do input e depois a descrição', () => {
      const noSub = agent('a', null, { input: { subagent_type: 'planner', description: 'planejar' } })
      const w = edit('w', 'tu-a')
      expect(buildItemTree([noSub, w]).originOf(w)).toBe('planner')
      const onlyDesc = agent('b', 'running', { input: { description: 'fazer X' }, subagent: sub('running', { subagent_type: '', description: 'fazer X' }) })
      const w2 = edit('w2', 'tu-b')
      expect(buildItemTree([onlyDesc, w2]).originOf(w2)).toBe('fazer X')
    })

    it('aninhado, usa o pai imediato', () => {
      const outer = agent('o', 'running')
      const inner = tool('i', 'Agent', { subagent_type: 'coder' }, 'tu-o')
      const w = edit('w', 'tu-i')
      expect(buildItemTree([outer, inner, w]).originOf(w)).toBe('coder')
    })

    it('item sem pai, ou de pai desconhecido, não tem origem', () => {
      const top = edit('t', null)
      const orphan = edit('o', 'tu-fantasma')
      const tree = buildItemTree([top, orphan])
      expect(tree.originOf(top)).toBeUndefined()
      expect(tree.originOf(orphan)).toBeUndefined()
    })
  })
})
