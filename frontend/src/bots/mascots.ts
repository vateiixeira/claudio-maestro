import { NEW_COLOR_BUTTER, NEW_COLOR_GRAPHITE, NEW_COLOR_INK, NEW_COLOR_LAVENDER, NEW_COLOR_MINT, NEW_COLOR_PEACH, NEW_COLOR_PINK, NEW_COLOR_SAGE, NEW_COLOR_SKY, NEW_COLOR_SLATE, NEW_COLOR_WHITE } from './texts'

// The mascots and tile colors a bot can have. The lists are the backend's (`bots/store.py`): `backend/tests/api/test_bot_home_api.py`
// reads this file and checks they are the same, so the three declarations below stay plain array literals.
// The pictures are the Orca's (MIT, Lovecast Inc.: the LICENSE beside them in `assets/bot-mascots`).

export const MASCOTS: string[] = [
  'A1', 'B1', 'D1', 'E1', 'F1', 'G1', 'H1', 'H2', 'I1', 'J1',
  'K2', 'L2', 'M1', 'N1', 'O1', 'P3', 'Q1', 'R3', 'S2', 'T1',
]

// S2 is retired: a bot that already has it keeps it, but nobody picks it for a new one.
export const PICKABLE_MASCOTS: string[] = [
  'A1', 'B1', 'D1', 'E1', 'F1', 'G1', 'H1', 'H2', 'I1', 'J1',
  'K2', 'L2', 'M1', 'N1', 'O1', 'P3', 'Q1', 'R3', 'T1',
]

// Sky, White, Lavender, Pink, Peach, Butter, Sage, Mint, Slate, Graphite, Ink.
export const COLORS: string[] = [
  '#b3dbf4', '#ffffff', '#c9b8e8', '#f4c4cf', '#f8cfa8', '#f6e3a1',
  '#c5dfb5', '#b5e3d8', '#8fa3b8', '#3a3f4b', '#1f2126',
]

export const DEFAULT_COLOR = '#b3dbf4'

const COLOR_NAMES: Record<string, string> = {
  '#b3dbf4': NEW_COLOR_SKY,
  '#ffffff': NEW_COLOR_WHITE,
  '#c9b8e8': NEW_COLOR_LAVENDER,
  '#f4c4cf': NEW_COLOR_PINK,
  '#f8cfa8': NEW_COLOR_PEACH,
  '#f6e3a1': NEW_COLOR_BUTTER,
  '#c5dfb5': NEW_COLOR_SAGE,
  '#b5e3d8': NEW_COLOR_MINT,
  '#8fa3b8': NEW_COLOR_SLATE,
  '#3a3f4b': NEW_COLOR_GRAPHITE,
  '#1f2126': NEW_COLOR_INK,
}

/** The name of a palette color, or the hex itself for one the palette does not list. */
export function colorName(color: string): string {
  return COLOR_NAMES[color.toLowerCase()] ?? color
}

const pictures = import.meta.glob<string>('../assets/bot-mascots/*.svg', { eager: true, query: '?url', import: 'default' })
const byId = new Map<string, string>()
for (const [path, url] of Object.entries(pictures)) {
  const id = path.split('/').pop()?.replace(/\.svg$/, '')
  if (id) byId.set(id, url)
}

/** The picture of a mascot; empty for an id the app does not know. */
export function mascotUrl(mascot: string): string {
  return byId.get(mascot) ?? ''
}
