# Cláudio Maestro

App local para desktop e navegador que reúne numa tela só as sessões do Claude em vários projetos. Roda na máquina de quem usa e controla as sessões pelo Claude Agent SDK em Python. O desktop usa Tauri 2/Rust e supervisiona o mesmo backend como sidecar. Uma pessoa por instalação, sem acesso pela rede.

Resolve dois problemas: a extensão do VSCode é pesada e ruim para multiprojeto, e o terminal dificulta ler diffs, saídas e estados. Na dúvida entre duas soluções, prefira a que mantém o app leve e a leitura clara. O app não deve virar um IDE.

## Documentos

| Arquivo | Para que serve |
|---|---|
| `README.md` | O que é, instalação, configuração |
| `CONTRIBUTING.md` | Ambiente de desenvolvimento, regras, commits e PRs |
| `SECURITY.md` | Modelo de ameaça e como relatar falhas |
| `PRODUCT.md` | Para quem é, princípios de design e identidade visual |
| `ROADMAP.md` | O que pode vir a seguir |
| `CHANGELOG.md` | O que mudou em cada versão |

## Stack

- Monolito: `backend/`, `frontend/` e `frontend/src-tauri/` no mesmo repositório, `pyproject.toml` na raiz.
- Backend: Python 3.13, FastAPI, uv, SQLite, `claude-agent-sdk` 0.2.161 ou superior, pytest, ruff. Código em `backend/claudio_maestro/`.
- Frontend: Vue 3, Vite, TypeScript, Pinia, Vue Router, Tailwind CSS, Vitest, pnpm.
- Desktop: Tauri 2, Rust, PyInstaller, plugins nativos e updater assinado. Shell em `frontend/src-tauri/`; packaging em `packaging/`.

## Execução

| Modo | Comando | Endereço |
|---|---|---|
| Uso | `uv run claudio-maestro` (compila o frontend quando preciso e serve tudo) | `http://localhost:6660` |
| Desenvolvimento, backend | uvicorn com `--reload` | `127.0.0.1:6660` |
| Desenvolvimento, frontend | Vite, com proxy de `/api` e `/ws` para o backend | `http://localhost:6600` |
| Desenvolvimento, desktop | Tauri com Vite e sidecar Python congelado | janela nativa |

Portas: `MAESTRO_PORT` (backend e modo de uso), `MAESTRO_DEV_PORT` (Vite) e `MAESTRO_PREVIEW_PORT` (Vite de uma worktree, desligada por padrão; veja o `CONTRIBUTING.md`). Ficam entre 1024 e 65535; não use 6665 a 6669, que os navegadores bloqueiam.

### Comandos

Rode a partir da raiz do repositório. Na primeira vez: `uv sync` e `pnpm --dir frontend install`.

```bash
uv run claudio-maestro                                                                              # app completo
uv run uvicorn claudio_maestro.app:app --reload --reload-dir backend --host 127.0.0.1 --port 6660   # backend (desenvolvimento)
pnpm --dir frontend dev                                                                             # frontend (desenvolvimento)
uv run pytest                                                                                       # testes do backend
uv run ruff check                                                                                   # lint do backend
pnpm --dir frontend test                                                                            # testes do frontend
pnpm --dir frontend build                                                                           # compilação do frontend
pnpm --dir frontend e2e                                                                             # testes E2E no navegador (Playwright, Chrome do sistema, backend isolado na porta 6620 a 6659, uma por worktree; `MAESTRO_E2E_PORT` força)
pnpm --dir frontend desktop:dev                                                                     # desktop Tauri com sidecar
pnpm --dir frontend desktop:build                                                                   # instaladores desktop
cargo test --manifest-path frontend/src-tauri/Cargo.toml                                             # testes Rust
uv run python scripts/build_sidecar.py                                                               # backend congelado
scripts/check.sh                                                                                    # verificações que a mudança pede (--e2e inclui o E2E, --full roda o mesmo que a CI)
uv run python scripts/sdk_smoke.py                                                                  # teste manual contra o SDK real (consome assinatura ou créditos)
```

## Desktop e desempenho

- `frontend/src-tauri/src/backend.rs` supervisiona o sidecar, descobre a porta dinâmica, faz health check com token e reinicia com backoff. `lib.rs` cuida das janelas e comandos nativos; `frontend/src/runtime.ts` centraliza as bases HTTP/WebSocket e a autenticação. Não fixe portas nem tokens no frontend.
- Para reutilizar um ambiente Vite/backend já aberto, use `MAESTRO_DESKTOP_DEV_URL=http://localhost:6600` e aponte `build.devUrl` para a mesma origem. Esse modo não inicia o sidecar e aceita somente HTTP loopback. Ao servir o frontend em outra porta, o proxy do Vite usa `changeOrigin` para apresentar o `Host` do backend.
- O backend congelado inclui os helpers necessários para `agentd`, PTY e autenticação. `scripts/build_sidecar.py` gera o sidecar; `scripts/desktop_release.py` e `scripts/release.py` cuidam dos artefatos desktop.
- Links HTTP/HTTPS e arquivos externos usam as ações nativas; o terminal nativo abre na pasta validada da sessão. Não contorne essas validações usando o shell da WebView.
- Os ícones ficam em `frontend/src-tauri/icons/`. Além da configuração do bundle, `app_icon`/`install_window_icon` aplicam o PNG à janela principal e aos leitores; a feature oficial `image-png` do Tauri habilita a decodificação.
- O monitor opcional de FPS fica em Preferências → Aparência → Desempenho. `MAESTRO_DESKTOP_PERF=1` ativa o estado inicial de diagnóstico. `performance.rs` mede `requestAnimationFrame`, Event Timing, alvo da entrada, DOM e turnos; o WebKitGTK pode não oferecer `longtask`. Descarte amostras em segundo plano ao comparar resultados.
- Prefira animações de `transform` e `opacity`. `DeferredTurn.vue` adia a montagem de turnos fora da rolagem e `content-visibility` evita desenhar o que está fora da tela; buscas e saltos para subagentes revelam o conteúdo necessário. Ao mudar essa lógica, rode os E2E de conversa, busca, rolagem e turnos antes de considerar virtualização mais complexa ou `KeepAlive`.

## Regras

- Escreva os testes antes do código que eles cobrem. Fluxo novo de tela ganha também um spec em `frontend/e2e/`.
- No frontend use só `pnpm` (`pnpm --dir frontend test`, `pnpm --dir frontend exec vitest ...`). Nunca `npx` nem `yarn`: o `npx` já criou arquivos do Yarn PnP em `frontend/` e quebrou a compilação.
- Textos da interface e documentação em português brasileiro. Código e identificadores em inglês.
- Não use a marca "Claude Code" na interface.
- As conversas ficam em `~/.claude/projects`, compatíveis com o CLI. O SQLite guarda só metadados. A busca no conteúdo usa um índice à parte, `search.db` na pasta de dados: é só um cache descartável do texto das conversas, reconstruído a partir de `~/.claude/projects`.
- Commits: `[Tipo] Título` em português, verbo no infinitivo, até 72 caracteres, sem ponto final. Tipos: Feat, Bugfix, Refactor, UI, Docs, Test, Chore, Release. Um commit por unidade lógica.
- Mudanças que o usuário percebe entram no `CHANGELOG.md`, em "Não lançado".
- Ao relatar, separe o que você rodou e viu passar do que só escreveu.

## Segurança

O app executa comandos na máquina, então qualquer site aberto no navegador é uma ameaça a um servidor local.

- Escute só em 127.0.0.1.
- Recuse requisições cujo `Host` não seja `localhost` ou `127.0.0.1` nas portas do app.
- Recuse WebSockets e requisições que alteram estado cuja origem não seja a do próprio app.
- No modo web, não libere CORS. No desktop, libere somente as origens exatas da WebView e do Vite de desenvolvimento, com porta loopback dinâmica e token aleatório por execução.
- Toda requisição a `/api/` precisa do cabeçalho `X-Maestro: 1`; no desktop também exige `Authorization: Bearer`. Os WebSockets desktop autenticam o token por subprotocolo, nunca pela URL.
- Todo `git` passa por `run_git` em `backend/claudio_maestro/gitinfo.py`, que neutraliza fsmonitor, pager, hooks, diff externo, textconv, filtros e submódulos. Não chame `git` por outro caminho.
- Todo caminho recebido precisa estar, depois de resolvido, dentro da pasta de um projeto registrado. A única exceção é uma worktree git ligada a um repositório que está dentro de um projeto, comprovada pelo ponteiro `.git` de ida e volta (com `realpath`) e pela saída de `git worktree list` desse repositório.
- Execute git, o `claude`, o editor e o seletor de pastas com argumentos em lista, sem shell. A única exceção é o terminal da sessão (`terminal.py`), que é um shell interativo por definição: abre só na pasta validada da sessão, por WebSocket com `Origin` do app, e só roda comando digitado ou com o clique no play.

## Testes contra o SDK real

Os testes automatizados nunca tocam o SDK real. Ele fica atrás de uma interface, e os testes usam um cliente falso.

Testes manuais contra o SDK real consomem a assinatura ou os créditos de quem roda:

- Poucas chamadas, prompts mínimos, modelo `haiku`.
- Pasta temporária e `setting_sources=[]`, para não disparar hooks e plugins.
- Apague as sessões de teste com `delete_session` ao terminar.
- Dentro de uma sessão do Claude Code, remova do ambiente as variáveis que começam com `CLAUDE` antes de iniciar o SDK.

## Agentes

`.claude/agents/` tem quatro agentes para quem contribui com o Claude Code: `implementer` (implementa com testes antes), `reviewer` (revisa uma tarefa), `milestone-reviewer` (revisão profunda de um conjunto de mudanças) e `e2e-tester` (testa o frontend no navegador, escreve os specs de `frontend/e2e/` e devolve APROVADO ou REPROVADO). Subagentes não fazem commit.

Os revisores não alteram o repositório: não têm `Edit`, e o `Write` fica para reproduções no scratchpad. O `reviewer` roda em Sonnet; quando a tarefa toca uma área crítica, chame-o com `model: "opus"`. Áreas críticas:

- `security.py` (Host, Origin, token desktop, validação de caminhos) e todo código que recebe caminhos ou chama `resolve_within`/`is_within` (hoje `fs.py`, `filesearch.py`, `history.py`, `projects.py`, `api/fs.py`, `api/git.py`, `api/gitops.py`, `api/plans.py`, `api/editor.py`, `api/org.py`, `api/projects.py`, `org/service.py`, `org/ci.py`, `org/worktrees.py` e `org/files.py`).
- `desktop_server.py`, `instance.py`, `runtime.py` e `frontend/src-tauri/` controlam autenticação, trava de instância, subprocessos e o ciclo de vida do sidecar; mudanças ali são críticas.
- Todo código que inicia processos: `gitinfo.py` (o `run_git`), `gitops.py`, `gitfetch.py`, `worktree.py`, `picker.py`, `systemopen.py`, `claudecli.py`, `api/claude_cli.py`, `api/editor.py`, `terminal.py`, `termmarks.py`, `api/terminal.py`, `cli.py`, `scripts/e2e_server.py` (garante que o E2E não toque nos dados reais), `agent/` e `agentd/` (inclusive o socket e o ciclo de vida das sessões).
- `org/` (o pacote todo): guarda os segredos dos agentes em `agents/<slug>/secrets.env` (600), cria worktrees por tarefa dentro do projeto, inicia processos (`gh` em `org/gh_comments.py`, `run_git` em `org/ci.py` e `org/worktrees.py`), controla a fila de despertar e o ciclo de vida das execuções, e migra os dados antigos.
- `usage.py` e qualquer código que leia credenciais do CLI.
- Migrações em `db.py` e tudo que escreve em `~/.claude/projects`.
