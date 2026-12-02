import type { AgentProvider, Effort, ModelInfo, PermissionMode } from './types/api'

export const PROVIDER_NAMES: Record<AgentProvider, string> = { claude: 'Claude', kimi: 'Kimi Code', codex: 'Codex' }

export const EFFORT_LABELS: Record<Effort, string> = {
  none: 'desativado',
  minimal: 'mínimo',
  low: 'baixo',
  medium: 'médio',
  high: 'alto',
  xhigh: 'muito alto',
  max: 'máximo',
  ultra: 'ultra',
}
export const ALL_EFFORTS: Effort[] = ['low', 'medium', 'high', 'xhigh', 'max']
export const KIMI_EFFORTS: Effort[] = ['low', 'high', 'max']
export const CODEX_EFFORTS = Object.keys(EFFORT_LABELS) as Effort[]

export function codexEffortLevels(model?: ModelInfo): Effort[] {
  return (model?.supportedEffortLevels ?? []).filter((level) => CODEX_EFFORTS.includes(level))
}

export function codexDefaultModel(models: ModelInfo[], configured: string | null = null): ModelInfo | undefined {
  return models.find((model) => model.value === configured) ?? models.find((model) => model.isDefault)
}
export const MODE_LABELS: Record<PermissionMode, string> = {
  default: 'Pede permissão',
  acceptEdits: 'Aceita edições',
  plan: 'Planejamento',
  bypassPermissions: 'Sem perguntas',
  auto: 'Automático',
  dontAsk: 'Só o pré-aprovado',
}
export const CODEX_MODE_DESCRIPTIONS: Record<PermissionMode, string> = {
  default: 'Começa em modo de leitura e pede permissão para ações que exigem aprovação.',
  acceptEdits: 'Permite edições na pasta de trabalho e pede aprovação para sair dela.',
  plan: 'Usa o modo de planejamento do Codex para explorar e propor um plano.',
  bypassPermissions: 'Executa com acesso completo. Pede confirmação ao ativar.',
  auto: 'Permite edições na pasta de trabalho e usa a revisão automática do Codex.',
  dontAsk: 'Permite ações dentro do isolamento da pasta de trabalho, sem pedir acesso adicional.',
}
// A mode the CLI knows but the app does not shows its raw value.
export const modeLabel = (m: string) => MODE_LABELS[m as PermissionMode] ?? m

// Every mode the app offers. "Sem perguntas" is among them: wherever it can be chosen, a confirmation comes first.
export const ALL_MODES = Object.keys(MODE_LABELS) as PermissionMode[]
