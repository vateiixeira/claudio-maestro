<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import { useRouter } from 'vue-router'
import FolderBrowser from '../components/FolderBrowser.vue'
import BranchLabel from '../components/git/BranchLabel.vue'
import ProjectLook from '../components/project/ProjectLook.vue'
import { PROJECT_COLORS } from '../components/project/projectColors'
import { BTN, BTN_PRIMARY, ERROR } from '../components/ui/buttonStyles'
import KindMark from '../components/ui/KindMark.vue'
import PageFrame from '../components/ui/PageFrame.vue'
import TextField from '../components/ui/TextField.vue'
import { errorMessage, listRepos, pickFolder } from '../api/http'
import { tildePath } from '../format'
import { projectEmojis, setProjectEmoji } from '../projectIdentity'
import { dirBranchText } from '../stores/git'
import type { FoundRepo } from '../types/api'
import { useProjectsStore } from '../stores/projects'

const projects = useProjectsStore()
const router = useRouter()

type Folder = { name: string; path: string; display: string; git: boolean; branch: string | null; detached: boolean }
const folder = ref<Folder | null>(null)
// Repositories under the selected folder, found the way a project finds them.
const found = ref<FoundRepo[]>([])
const limitReached = ref(false)
const reposLoading = ref(false)
const reposError = ref<string | null>(null)
const home = ref<string | null>(null)
const picking = ref(false)
const pickError = ref<string | null>(null)
const name = ref('')
// Start with a color no project uses yet, so new projects stand apart in the menu.
const used = new Set(projects.projects.map((p) => p.color.toUpperCase()))
const color = ref((PROJECT_COLORS.find((c) => !used.has(c.value)) ?? PROJECT_COLORS[0]!).value)
// The emoji follows the name until the person picks one. The new project gets the highest id, so it suggests last.
const chosenEmoji = ref<string | null>(null)
const NEW_ID = Number.MAX_SAFE_INTEGER
const emoji = computed(() => chosenEmoji.value ?? projectEmojis([...projects.projects, { id: NEW_ID, name: name.value }]).get(NEW_ID) ?? '')
const submitting = ref(false)
const error = ref<string | null>(null)

const canSubmit = computed(() => folder.value !== null && name.value.trim().length > 0 && !submitting.value)

// Each listing takes a number; only the newest one may show its answer.
let reposGen = 0
// A new listing (or leaving the screen) cancels the previous one, so big folders
// do not pile up git processes in the backend.
let reposAbort: AbortController | null = null
onBeforeUnmount(() => {
  reposGen++
  reposAbort?.abort()
  reposAbort = null
})

async function loadRepos(path: string): Promise<void> {
  const mine = ++reposGen
  reposAbort?.abort()
  const controller = new AbortController()
  reposAbort = controller
  found.value = []
  limitReached.value = false
  reposError.value = null
  reposLoading.value = true
  try {
    const result = await listRepos(path, controller.signal)
    if (mine !== reposGen) return
    found.value = result.repos
    limitReached.value = result.limit_reached === true
  } catch (e) {
    if (mine === reposGen && !controller.signal.aborted) reposError.value = errorMessage(e)
  } finally {
    if (mine === reposGen) reposLoading.value = false
    if (reposAbort === controller) reposAbort = null
  }
}

function repoName(repo: FoundRepo): string {
  return repo.rel_path === '.' ? repo.name : repo.rel_path
}

function repoBranch(repo: FoundRepo): string {
  return repo.branch ? dirBranchText(repo.branch, repo.detached) : 'branch indisponível'
}

// The folder suggests the name; a name the person wrote stays when they pick another folder.
let suggested = ''
function choose(selected: Folder): void {
  folder.value = selected
  if (!name.value.trim() || name.value === suggested) name.value = selected.name.slice(0, 100)
  suggested = selected.name.slice(0, 100)
  error.value = null
  pickError.value = null
  void loadRepos(selected.path)
}

function onSelect(selected: Folder): void {
  choose(selected)
}

// The system picker: the answer is only a path, so the folder is described by /api/fs/repos.
async function pickFolderNative(): Promise<void> {
  if (picking.value) return
  picking.value = true
  pickError.value = null
  try {
    const result = await pickFolder()
    if (result.path) {
      choose({
        name: result.path.split('/').filter(Boolean).pop() ?? result.path,
        path: result.path,
        display: tildePath(result.path, home.value),
        git: false,
        branch: null,
        detached: false,
      })
    }
  } catch (e) {
    pickError.value = errorMessage(e)
  } finally {
    picking.value = false
  }
}

async function submit(): Promise<void> {
  if (!canSubmit.value || !folder.value) return
  submitting.value = true
  error.value = null
  try {
    const project = await projects.create({ name: name.value.trim(), path: folder.value.path, color: color.value })
    if (chosenEmoji.value) setProjectEmoji(project.id, chosenEmoji.value)
    await router.push({ name: 'project', params: { id: project.id } })
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    submitting.value = false
  }
}

function cancel(): void {
  if (router.options.history.state.back) router.back()
  else router.push('/inbox')
}
</script>

<template>
  <PageFrame title="Novo projeto" lead="Um projeto é uma pasta desta máquina. As conversas trabalham nela e enxergam tudo o que estiver dentro.">
    <form aria-label="Novo projeto" @submit.prevent="submit">
      <div class="@container">
        <div class="grid grid-cols-1 gap-x-14 gap-y-9 @3xl:grid-cols-2">
          <section aria-labelledby="new-project-folder" class="flex min-w-0 flex-col gap-3">
            <h2 id="new-project-folder" class="m-0 text-base font-semibold">Pasta</h2>
            <div class="flex flex-wrap items-center gap-x-3 gap-y-2">
              <button type="button" data-test="pick-folder" :class="BTN" :disabled="picking" @click="pickFolderNative">
                {{ picking ? 'Aguardando a escolha…' : 'Escolher pasta…' }}
              </button>
              <span class="text-[0.8125rem] text-fg-muted">Abre o seletor do sistema. Ou escolha na lista.</span>
            </div>
            <p v-if="pickError" data-test="pick-error" role="alert" :class="ERROR">{{ pickError }}</p>
            <FolderBrowser :selected="folder?.path ?? null" @select="onSelect" @home="home = $event" />
          </section>

          <section aria-labelledby="new-project-look" class="flex min-w-0 flex-col gap-6">
            <h2 id="new-project-look" class="sr-only">Nome, emoji e cor</h2>
            <!-- How the project will show in the lists, as the choices are made. -->
            <div class="flex min-w-0 items-center gap-3.5">
              <KindMark data-test="new-project-mark" :identity="{ emoji, color }" :size="52" />
              <div class="min-w-0">
                <div class="truncate text-lg font-semibold" :class="{ 'text-fg-subtle': !name.trim() }">{{ name.trim() || 'Escolha uma pasta' }}</div>
                <div data-test="selected-path" class="text-xs break-all text-fg-muted" :class="{ 'font-mono': folder }">
                  {{ folder?.display ?? 'Nenhuma pasta selecionada' }}
                </div>
              </div>
            </div>

            <TextField v-model="name" label="Nome" :max="100" test="project-name" placeholder="A pasta sugere um nome" />

            <div v-if="folder" data-test="found-repos" class="flex flex-col gap-1.5">
              <div class="flex items-baseline gap-3 text-sm">
                <span class="grow font-medium text-fg">Repositórios encontrados</span>
                <span v-if="!reposLoading && !reposError && found.length" class="text-xs text-fg-muted">{{ found.length === 1 ? '1 repositório' : `${found.length} repositórios` }}</span>
              </div>
              <p v-if="reposLoading" role="status" class="m-0 text-sm text-fg-muted">Procurando repositórios…</p>
              <p v-else-if="reposError" data-test="repos-error" role="status" class="m-0 text-sm text-diff-del-fg">Não foi possível procurar os repositórios. {{ reposError }}</p>
              <p v-else-if="found.length === 0" class="m-0 text-sm text-fg-muted">sem repositório git</p>
              <ul v-else class="scroll-thin m-0 flex max-h-56 list-none flex-col overflow-y-auto border-t border-line p-0">
                <li v-for="repo in found" :key="repo.path" data-test="found-repo" class="flex min-h-9 shrink-0 items-center gap-3 border-b border-line">
                  <span class="min-w-0 grow truncate font-mono text-xs">{{ repoName(repo) }}</span>
                  <BranchLabel :text="repoBranch(repo)" muted class="max-w-[50%]" />
                </li>
              </ul>
              <p v-if="limitReached" data-test="repo-limit" class="m-0 text-xs text-fg-muted">
                Mais de 50 repositórios; só os 50 primeiros serão acompanhados.
              </p>
            </div>

            <ProjectLook :emoji="emoji" :color="color" :resettable="chosenEmoji !== null" @emoji="chosenEmoji = $event" @color="color = $event" @reset="chosenEmoji = null" />
          </section>
        </div>
      </div>

      <!-- Always in reach: the list of folders and the emojis are longer than the screen of a phone. -->
      <footer class="sticky bottom-0 mt-8 flex flex-col gap-2 border-t border-line bg-surface py-3">
        <p v-if="error" role="alert" :class="ERROR">{{ error }}</p>
        <div class="flex justify-end gap-2">
          <button type="button" data-test="cancel" :class="BTN" @click="cancel">Cancelar</button>
          <button type="submit" data-test="create" :class="[BTN_PRIMARY, 'max-sm:grow']" :disabled="!canSubmit">
            {{ submitting ? 'Criando…' : 'Criar projeto' }}
          </button>
        </div>
      </footer>
    </form>
  </PageFrame>
</template>
