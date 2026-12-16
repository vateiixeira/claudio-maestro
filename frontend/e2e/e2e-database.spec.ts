import { mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { afterEach, describe, expect, it } from 'vitest'
import { e2eDatabase } from './e2e-database'

const made: string[] = []
const scratch = () => {
  const dir = mkdtempSync(path.join(tmpdir(), 'guard-'))
  made.push(dir)
  return dir
}
afterEach(() => { for (const dir of made.splice(0)) rmSync(dir, { recursive: true, force: true }) })

/** `<root>/data/maestro.db` and the home of a bot in `<root>/data/bots/ada`. */
function layout(root: string): string {
  const home = path.join(root, 'data', 'bots', 'ada')
  mkdirSync(home, { recursive: true })
  writeFileSync(path.join(root, 'data', 'maestro.db'), '')
  return home
}

describe('e2eDatabase', () => {
  it('aceita o banco de uma pasta maestro-e2e-XXXX dentro da pasta temporária', () => {
    const tmp = scratch()
    const home = layout(path.join(tmp, 'maestro-e2e-abc123'))
    expect(e2eDatabase(home, tmp)).toBe(path.join(path.resolve(tmp), 'maestro-e2e-abc123', 'data', 'maestro.db'))
  })

  it('recusa um banco que não está numa pasta do E2E, mesmo dentro da pasta temporária', () => {
    const tmp = scratch()
    const home = layout(path.join(tmp, 'meus-dados'))
    expect(() => e2eDatabase(home, tmp)).toThrow(/recuso gravar/)
  })

  it('recusa um banco fora da pasta temporária, ainda que o nome pareça o do E2E', () => {
    const tmp = scratch()
    const elsewhere = scratch()
    const home = layout(path.join(elsewhere, 'maestro-e2e-abc123'))
    expect(() => e2eDatabase(home, tmp)).toThrow(/recuso gravar/)
  })

  it('recusa quando o banco não existe', () => {
    const tmp = scratch()
    const home = path.join(tmp, 'maestro-e2e-abc123', 'data', 'bots', 'ada')
    mkdirSync(home, { recursive: true })
    expect(() => e2eDatabase(home, tmp)).toThrow(/não existe/)
  })

  it('segue o link: uma pasta do E2E que aponta para os dados reais é recusada', () => {
    const tmp = scratch()
    const real = scratch()
    layout(path.join(real, 'dados'))
    symlinkSync(path.join(real, 'dados'), path.join(tmp, 'maestro-e2e-link'))
    expect(() => e2eDatabase(path.join(tmp, 'maestro-e2e-link', 'data', 'bots', 'ada'), tmp)).toThrow(/recuso gravar/)
  })
})
