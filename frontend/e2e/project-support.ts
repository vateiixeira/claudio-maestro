import { mkdir, mkdtemp } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { dirname, join, relative } from 'node:path'
import type { Page } from '@playwright/test'
import { expect } from './fixtures'

export interface Project { id: number; name: string; path: string }

export async function listProjects(page: Page): Promise<Project[]> {
  const response = await page.request.get('/api/projects', { headers: { 'X-Maestro': '1' } })
  return (await response.json()) as Project[]
}

/** A project of the test's own, in a disposable folder next to the seeded ones. */
export async function createProject(page: Page, baseURL: string | undefined, name: string, ...inside: string[]) {
  const seeded = (await listProjects(page)).find((entry) => entry.name === 'Loja Demo')!
  // Only write inside the server's disposable fake home, never the real user's home.
  expect(relative(tmpdir(), seeded.path)).toMatch(/^maestro-e2e-[^/]+\/home\/projetos\/loja-demo$/)
  const root = await mkdtemp(join(dirname(seeded.path), 'projeto-do-bot-'))
  const path = join(root, ...inside)
  await mkdir(path, { recursive: true })
  const response = await page.request.post('/api/projects', { headers: { 'X-Maestro': '1', Origin: new URL(baseURL!).origin }, data: { name, path, color: '#2f81f7' } })
  expect(response.status()).toBe(201)
  return { ...((await response.json()) as Project), root }
}
