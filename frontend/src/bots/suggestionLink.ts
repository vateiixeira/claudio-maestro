import type { RouteLocationRaw } from 'vue-router'

/**
 * What a suggestion says its link is (RA K 9.2): `loja#12` for a pull request or an issue of GitHub, `loja` for a repository,
 * else the host without `www.`. Something that is not an address stays as it came.
 */
export function suggestionLinkLabel(link: string): string {
  let url: URL
  try {
    url = new URL(link)
  } catch {
    return link
  }
  const host = url.hostname.replace(/^www\./, '')
  if (host === 'github.com') {
    const [, owner, repo, kind, number] = url.pathname.split('/')
    if (owner && repo && (kind === 'pull' || kind === 'issues') && number && /^\d+$/.test(number)) return `${repo}#${number}`
    if (owner && repo) return repo
  }
  return host
}

/** The page of a bot, asking it to open its Suggestions (`?reveal=suggestions`). */
export function suggestionsRevealRoute(botId: string): RouteLocationRaw {
  return { name: 'bot', params: { id: botId }, query: { reveal: 'suggestions' } }
}
