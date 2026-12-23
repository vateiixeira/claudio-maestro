const LOCAL_ROOT = '/mnt/data/'
const SANDBOX_ROOT = `sandbox:${LOCAL_ROOT}`
const VISUALIZATION_PREFIX = 'visualize'
const VISUALIZATION_SUFFIX = ''

export function validArtifactPath(path: string): boolean {
  if (path.length > 4096 || /[\\\u0000-\u001f\u007f\p{Surrogate}]/u.test(path)) return false
  const parts = path.split('/')
  return parts.length <= 8 && parts.every((part) => part && !part.startsWith('.'))
}

export function localArtifactName(path: string): string | null {
  if (!path.startsWith(LOCAL_ROOT)) return null
  const name = path.slice(LOCAL_ROOT.length)
  return validArtifactPath(name) ? name : null
}

export function artifactName(href: string): string | null {
  if (href.slice(0, SANDBOX_ROOT.length).toLowerCase() !== SANDBOX_ROOT) return null
  try {
    const name = decodeURIComponent(href.slice(SANDBOX_ROOT.length).split(/[?#]/, 1)[0]!)
    return validArtifactPath(name) ? name : null
  } catch {
    return null
  }
}

/** `path` is as the Codex wrote it: in its artifacts folder or in a project. */
export function visualizationArtifact(line: string): { path: string; title: string } | null {
  if (!line.startsWith(VISUALIZATION_PREFIX) || !line.endsWith(VISUALIZATION_SUFFIX)) return null
  try {
    const payload = line.slice(VISUALIZATION_PREFIX.length, -VISUALIZATION_SUFFIX.length)
    const { path, title } = JSON.parse(payload) as { path?: unknown; title?: unknown }
    if (typeof path !== 'string' || !path.startsWith('/') || !/\.html?$/i.test(path)) return null
    return { path, title: (typeof title === 'string' && title.trim()) || 'Abrir visualização' }
  } catch {
    return null
  }
}

export function artifactHref(name: string): string {
  return `/artefatos?nome=${encodeURIComponent(name)}`
}

const imageTypes = new Map([
  ['png', 'image/png'], ['jpg', 'image/jpeg'], ['jpeg', 'image/jpeg'], ['gif', 'image/gif'],
  ['webp', 'image/webp'], ['avif', 'image/avif'], ['bmp', 'image/bmp'],
])

export function artifactImageType(name: string): string | undefined {
  const dot = name.lastIndexOf('.')
  return dot > 0 ? imageTypes.get(name.slice(dot + 1).toLowerCase()) : undefined
}

const mediaTypes = new Map([
  ['mp4', 'video/mp4'], ['m4v', 'video/mp4'], ['mov', 'video/quicktime'], ['webm', 'video/webm'], ['ogv', 'video/ogg'],
  ['mp3', 'audio/mpeg'], ['wav', 'audio/wav'], ['m4a', 'audio/mp4'], ['aac', 'audio/aac'], ['ogg', 'audio/ogg'],
  ['opus', 'audio/ogg'], ['flac', 'audio/flac'],
])

export function artifactMediaType(name: string): string | undefined {
  return mediaTypes.get(/\.([a-z0-9]+)$/i.exec(name)?.[1]?.toLowerCase() ?? '')
}
