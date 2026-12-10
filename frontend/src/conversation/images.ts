// Images attached to a message or to a comment on an item: same limits as the backend.

const MEGABYTE = 1024 * 1024

export const IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/gif', 'image/webp']
export const MAX_IMAGE_BYTES = 5 * MEGABYTE
export const MAX_IMAGES = 10
/** Sum of the images of one message, decoded. */
export const MAX_TOTAL_BYTES = 30 * MEGABYTE

/** What a send accepts: how many images, how big each one, how big all together (decoded), and what carries them. */
export interface ImageLimits {
  maxCount: number
  maxBytes: number
  maxTotalBytes: number
  /** The thing that carries the images, as the messages of refusal name it. */
  what: 'mensagem' | 'comentário'
}

/** The limits of a message of a conversation (the default). */
export const MESSAGE_IMAGE_LIMITS: ImageLimits = { maxCount: MAX_IMAGES, maxBytes: MAX_IMAGE_BYTES, maxTotalBytes: MAX_TOTAL_BYTES, what: 'mensagem' }
/** The limits of a comment on an item of a bot (`validate_images` of the backend, with `what="comentário"`). */
export const COMMENT_IMAGE_LIMITS: ImageLimits = { maxCount: 20, maxBytes: 50 * MEGABYTE, maxTotalBytes: 64 * MEGABYTE, what: 'comentário' }

const countProblem = (limits: ImageLimits) => `Até ${limits.maxCount} imagens por ${limits.what}.`
const totalProblem = (limits: ImageLimits) =>
  `As imagens de ${limits.what === 'mensagem' ? 'uma' : 'um'} ${limits.what} somam no máximo ${limits.maxTotalBytes / MEGABYTE} MB.`

export interface DraftImage {
  id: number
  name: string
  size: number
  mediaType: string
  /** `data:` URL, used for the thumbnail. */
  url: string
}

/** Base64 without the `data:` prefix, as the backend expects. */
export function base64Of(image: DraftImage): string {
  return image.url.slice(image.url.indexOf(',') + 1)
}

/** "120 KB", "1,5 MB". */
export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`
  return `${(bytes / (1024 * 1024)).toLocaleString('pt-BR', { maximumFractionDigits: 1 })} MB`
}

/** Error for a file that cannot be attached, or null. */
export function imageProblem(file: File, limits: ImageLimits = MESSAGE_IMAGE_LIMITS): string | null {
  if (!IMAGE_TYPES.includes(file.type)) {
    return `${file.name || 'Arquivo'}: formato não suportado. Use PNG, JPEG, GIF ou WebP.`
  }
  if (file.size > limits.maxBytes) return `${file.name || 'Imagem'} passa de ${limits.maxBytes / MEGABYTE} MB.`
  return null
}

function readAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result))
    reader.onerror = () => reject(reader.error)
    reader.readAsDataURL(file)
  })
}

let nextId = 1
export async function readImage(file: File): Promise<DraftImage> {
  const url = await readAsDataUrl(file)
  return {
    id: nextId++,
    name: file.name || 'Imagem colada',
    size: file.size,
    mediaType: file.type,
    url,
  }
}

/**
 * Checks format, size and count of `files` on top of the images already in `current`, reads the
 * accepted ones and pushes them into `current`. `added` is what was pushed; `error` gathers every
 * reason a file was left out, or is null. `current` may be a getter: the array is looked up again
 * after the reads, because the caller may have replaced it meanwhile (removing an image, finishing
 * a send). The limits are checked again on that array, right before the push, because another call
 * may have added images too: it never goes past them. Shared by the composer, the modal and the comment box (`limits`: a message's
 * unless the caller gives its own).
 */
export async function attachImages(
  source: DraftImage[] | (() => DraftImage[]),
  files: File[],
  limits: ImageLimits = MESSAGE_IMAGE_LIMITS,
): Promise<{ added: DraftImage[]; error: string | null }> {
  const now = () => (typeof source === 'function' ? source() : source)
  let current = now()
  const problems = new Set<string>()
  const accepted: File[] = []
  let total = current.reduce((sum, i) => sum + i.size, 0)
  for (const file of files) {
    const problem = imageProblem(file, limits)
    if (problem) problems.add(problem)
    else if (current.length + accepted.length >= limits.maxCount) {
      problems.add(countProblem(limits))
      break
    } else if (total + file.size > limits.maxTotalBytes) {
      problems.add(totalProblem(limits))
      break
    } else {
      accepted.push(file)
      total += file.size
    }
  }
  const results = await Promise.allSettled(accepted.map(readImage))
  // No await from here to the end: the check and the push cannot be interleaved with another call.
  current = now()
  total = current.reduce((sum, i) => sum + i.size, 0)
  const added: DraftImage[] = []
  for (const result of results) {
    if (result.status !== 'fulfilled') {
      problems.add('Não foi possível ler uma das imagens.')
    } else if (current.length >= limits.maxCount) {
      problems.add(countProblem(limits))
    } else if (total + result.value.size > limits.maxTotalBytes) {
      problems.add(totalProblem(limits))
    } else {
      current.push(result.value)
      added.push(result.value)
      total += result.value.size
    }
  }
  return { added, error: problems.size ? [...problems].join(' ') : null }
}

/** Image files of a paste or drop. */
export function filesFrom(transfer: { files?: ArrayLike<File> | null } | null | undefined): File[] {
  return Array.from(transfer?.files ?? [])
}
