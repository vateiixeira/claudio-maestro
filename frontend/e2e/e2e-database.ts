import { existsSync, realpathSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'

// The helpers of the E2E that write straight to the database must never reach the real one. The E2E server
// (`scripts/e2e_server.py`) keeps its data in `<tmp>/maestro-e2e-XXXX/data`, so a path outside that is refused.

const E2E_ROOT_PREFIX = 'maestro-e2e-'

/**
 * The database of the throwaway E2E server, found from the home of a bot (`<data>/bots/<folder>`). Throws, and writes
 * nothing, when the file is not `maestro-e2e-XXXX/data/maestro.db` inside the temporary folder (`tmp`, by default the system's).
 */
export function e2eDatabase(botHome: string, tmp: string = tmpdir()): string {
  const db = path.join(path.dirname(path.dirname(botHome)), 'maestro.db')
  if (!existsSync(db)) throw new Error(`E2E: o banco ${db} não existe; recuso gravar.`)
  const real = realpathSync(db)
  const root = realpathSync(tmp)
  const relative = path.relative(root, real).split(path.sep)
  const [top, data, file] = relative
  const inside = relative.length === 3 && !relative[0]!.startsWith('..') && top!.startsWith(E2E_ROOT_PREFIX) && data === 'data' && file === 'maestro.db'
  if (!inside) throw new Error(`E2E: o banco ${real} não está numa pasta ${E2E_ROOT_PREFIX}XXXX de ${root}; recuso gravar.`)
  return real
}
