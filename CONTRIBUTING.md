# Como contribuir

Obrigado pelo interesse! Issues e pull requests são bem-vindos, em português.

## Ambiente de desenvolvimento

Requisitos: os mesmos do [README](README.md#requisitos), mais Rust estável com `rustfmt` e `clippy` para o desktop. O `uv sync` instala também o PyInstaller. No Ubuntu, o Tauri precisa dos pacotes `libwebkit2gtk-4.1-dev`, `libappindicator3-dev`, `librsvg2-dev` e `patchelf`.

```bash
uv sync
pnpm --dir frontend install
```

No desenvolvimento rodam dois processos, os dois com recarga automática:

```bash
uv run uvicorn claudio_maestro.app:app --loop asyncio --reload --reload-dir backend --host 127.0.0.1 --port 6660   # backend
pnpm --dir frontend dev                                                                             # frontend
```

Use `--loop asyncio` também ao iniciar o uvicorn diretamente: é o loop usado pelo app e pelo E2E. Nas medições de consultas Git com vários subprocessos nesta máquina, ele teve menor latência que a seleção automática de `uvloop`; o resultado não representa uma comparação geral entre os dois loops.

Acesse **http://localhost:6600**. O Vite repassa `/api` e `/ws` para o backend. Para mudar as portas, use `MAESTRO_PORT` e `MAESTRO_DEV_PORT` (e o mesmo valor no `--port` do uvicorn).

Para não misturar com os seus dados de uso, aponte `MAESTRO_DATA_DIR` para outra pasta enquanto desenvolve.

### Desktop Tauri

O shell fica em `frontend/src-tauri/`; o backend é congelado pelo PyInstaller como sidecar. Os comandos abaixo compilam esse binário antes de abrir ou empacotar o app:

```bash
pnpm --dir frontend desktop:dev       # sidecar, Vite e janela Tauri com recarga
pnpm --dir frontend desktop:build     # sidecar e instaladores de release
pnpm --dir frontend desktop:test      # testes Rust
pnpm --dir frontend desktop:sidecar   # só o binário Python congelado
```

Use `MAESTRO_DATA_DIR`, `MAESTRO_HOME` e `CLAUDE_CONFIG_DIR` descartáveis ao explorar o desktop, como no servidor web de desenvolvimento. O bootstrap nativo escolhe a porta, entrega um token por execução ao frontend e espera o health autenticado antes de mostrar a interface. Não exponha esse token em logs.

Para usar a janela Tauri sobre um Vite/backend que já estão rodando, sem iniciar sidecar nem alterar os dados dessa instância:

```bash
MAESTRO_DESKTOP_DEV_URL=http://localhost:6600 pnpm --dir frontend exec tauri dev --no-dev-server --no-watch --config '{"build":{"devUrl":"http://localhost:6600/inbox","beforeDevCommand":"true"}}'
```

A variável aceita somente HTTP loopback. Nesse modo externo, a janela usa o frontend e o backend existentes e o encerramento do Tauri não derruba nenhum deles.

Para medir a renderização, use esse mesmo comando com `--release` e `MAESTRO_DESKTOP_PERF=1`. Um overlay no canto inferior esquerdo mostra FPS, tempo médio/p95/máximo de quadro, quadros acima de 25/50 ms, tarefas JavaScript longas quando a API existe, atraso de entrada e quantidade de animações. Amostras de dois segundos saem no log com o prefixo `MAESTRO_PERF`, incluindo o `data-test` do controle usado e somente o pathname da rota. A variável define o estado inicial para diagnóstico; em Preferências → Aparência → Desempenho, a chave **Monitor de FPS** alterna o overlay sem reiniciar e guarda a escolha localmente. Sem preferência salva nem a variável, o monitor fica desligado.

### Ver uma worktree ao lado do app

Para conferir uma mudança de frontend sem mexer no app que você está usando, suba um segundo Vite a partir da worktree, apontando para o mesmo backend. Ligue `MAESTRO_PREVIEW_PORT` no backend (ele passa a aceitar essa porta como do próprio app) e rode o Vite da worktree nela:

```bash
MAESTRO_PREVIEW_PORT=6610 uv run uvicorn claudio_maestro.app:app --loop asyncio --host 127.0.0.1 --port 6660   # backend, uma vez
MAESTRO_DEV_PORT=6610 pnpm --dir <worktree>/frontend dev                                        # preview da worktree
```

Acesse **http://localhost:6610**. O preview usa os dados reais do backend: o que você fizer nele vale de verdade. Mudanças de backend da worktree não aparecem aqui; para elas, suba outra instância com `MAESTRO_DATA_DIR` próprio. Na instância isolada com cópia do banco, use `MAESTRO_ROUTINES_SCHEDULER=0` e `MAESTRO_REMOTE_RECONNECT=0`, para não disparar horários nem reconexões automáticas de conversas marcadas na cópia. Mensagens manuais continuam sendo ações explícitas: não as envie a sessões reais na cópia. O E2E só responde pelos agentes com `MAESTRO_E2E_CHAT=1`, usando exclusivamente o cliente falso.

### Conferir o fluxo de tarefas sem dados reais

Para alterações no backend, prefira o servidor descartável do E2E a um Vite ligado ao app em uso. Na raiz da worktree, depois de compilar seu frontend, uma exploração com cliente falso pode usar:

```bash
MAESTRO_E2E_CHAT=1 MAESTRO_E2E_PORT=6648 uv run python scripts/e2e_server.py
```

Abra `http://127.0.0.1:6648/inicio`. O servidor monta seus próprios dados temporários e o cliente falso; o comando recusa portas dos serviços. Pare essa exploração antes do E2E automatizado. Não aponte o navegador para o backend de produção para testar objetivos, decisões ou comentários de PR. O cliente falso demonstra o fluxo, sem comprovar uma execução real do SDK, uma fonte externa ou CI.

Se uma reprodução exigir cópia consistente do SQLite, copie também os documentos privados referenciados e use uma pasta de dados própria. Mantenha `MAESTRO_ROUTINES_SCHEDULER=0` e `MAESTRO_REMOTE_RECONNECT=0`; uma nova porta, sozinha, não isola os dados. Para histórico isolado, use também um `CLAUDE_CONFIG_DIR` descartável. Não envie mensagens nem ative manualmente Remote Control de sessões reais na cópia: esses controles continuam explícitos e podem iniciar processos. Não encerre o agentd da instalação em uso.

O cenário do E2E vem de `scripts/e2e_server.py::_seed_agents`: no projeto "Loja Demo", os agentes `maestro` (no topo), `triagem` e `revisor` (subordinados dele), com tarefas em vários estados, uma decisão pendente e uma rotina que abre tarefas. Para a organização, nada precisa de uma cópia do banco real; se uma reprodução exigir uma, ligue `MAESTRO_ROUTINES_SCHEDULER=0`, `MAESTRO_REMOTE_RECONNECT=0` e `MAESTRO_AGENTD=0` e desligue o agente de resumos na cópia (`UPDATE app_state SET value = json_set(value, '$.enabled', json('false')) WHERE key = 'digest_agent'`), senão a cópia acorda agentes e conversas em dobro. Não use a cópia para simular um downgrade nem para apagar linhas: excluir um agente passa pela API, que a recusa enquanto ele trabalha; remover uma linha do banco não é procedimento de recuperação.

## Testes e verificações

```bash
uv run pytest                  # backend
uv run pytest -n auto          # backend em paralelo (metade dos núcleos na sua máquina, todos na CI)
uv run ruff check              # lint do backend
pnpm --dir frontend test       # frontend
pnpm --dir frontend build      # compilação e checagem de tipos
pnpm --dir frontend e2e        # testes de ponta a ponta no navegador
cargo fmt --manifest-path frontend/src-tauri/Cargo.toml -- --check
cargo clippy --manifest-path frontend/src-tauri/Cargo.toml -- -D warnings
cargo test --manifest-path frontend/src-tauri/Cargo.toml
uv run python scripts/build_sidecar.py
pnpm --dir frontend exec tauri build --debug --no-bundle
scripts/check.sh               # só o que a mudança pede
scripts/check.sh --e2e         # o que a mudança pede, mais o E2E
scripts/check.sh --all         # tudo, menos o E2E
scripts/check.sh --full        # tudo, igual à CI
```

Sem argumentos, o `scripts/check.sh` compara o que mudou com a `develop` (commitado ou não) e roda só o necessário: mudança em `backend/`, `pyproject.toml`, `uv.lock` ou `scripts/` roda o ruff e o pytest; em `frontend/`, os testes e a compilação; em `frontend/src-tauri/` ou `packaging/`, também fmt, clippy, testes Rust, sidecar e build Tauri; em `.github/` ou no próprio `check.sh`, tudo menos o E2E; só documentação, nada. Ele diz o que vai rodar e por quê, e roda todas as verificações escolhidas mesmo quando uma falha. Sem a `develop` (nem a local nem `origin/develop`), ele roda como `--all`. Rode `--full` quando quiser a mesma cobertura da CI.

A CI roda tudo isso (o mesmo que o `--full`) em cada pull request e em cada push na `main`: o backend no Linux e no macOS; o frontend, o E2E, o Rust, o sidecar e o build Tauri no Linux.

### Testes de ponta a ponta (E2E)

Os specs ficam em `frontend/e2e/` e usam o Playwright com o Google Chrome instalado na máquina (não baixam navegador). Sem o Google Chrome, rode `pnpm --dir frontend exec playwright install chrome`. `pnpm --dir frontend e2e` sobe sozinho um backend descartável (`scripts/e2e_server.py`), com projetos e conversas de exemplo num diretório temporário: nada toca em `~/.claude`, no seu banco ou no SDK. A porta vai de 6620 a 6659, uma por worktree (calculada a partir da pasta), então execuções de worktrees diferentes não colidem; `MAESTRO_E2E_PORT` força uma (nunca a dos serviços nem a do preview). Numa mesma worktree, rode uma execução por vez. O Playwright habilita `MAESTRO_E2E_CHAT=1` no servidor descartável: conversas de agentes recebem respostas determinísticas de um cliente falso, sem iniciar processos do SDK. As conversas comuns continuam recusando o agente. O servidor manual mantém a recusa por padrão; a mesma variável habilita o cliente falso para exploração.

Para explorar uma tela à mão, rode `uv run python scripts/e2e_server.py` de dentro da worktree (ele recusa se o `uv run` servir outro checkout) e abra `http://127.0.0.1:6620`, a porta padrão do servidor manual; pare-o antes de rodar o `pnpm --dir frontend e2e`. Com o Claude Code, o agente `e2e-tester` faz isso e escreve os specs (o [Playwright CLI](https://github.com/microsoft/playwright-cli) ajuda a descobrir seletores).

O receptor opcional de comentários do GitHub usa `MAESTRO_HOOKS_PORT`, em uma porta de loopback própria. Use outra porta que a dos serviços, do preview e do E2E. Os testes substituem o `gh` e não acessam o GitHub real.

## agentd

O agentd é o processo auxiliar que mantém os processos do agente vivos quando o backend reinicia. O código fica em `backend/claudio_maestro/agentd/`, só usa a biblioteca padrão do Python, e o protocolo tem versão (`PROTOCOL`).

- Um agentd já em execução continua com o código antigo. Quem muda o agentd precisa encerrá-lo para testar (`kill $(cat <data_dir>/agentd-v1.lock)`) ou subir o `PROTOCOL`.
- O binário desktop chama os subcomandos `agentd`, `terminal-helper` e `auth-key-helper` do mesmo executável congelado; o modo web continua usando `sys.executable` e módulos Python.
- Os testes automatizados usam clientes falsos e sockets/processos temporários. O smoke do sidecar congelado cobre o daemon real sem abrir sessões do SDK; a compatibilidade de uma instalação em uso deve ser ensaiada separadamente.
- O log fica em `<data_dir>/agentd.log`.
- O teste de contrato `backend/tests/test_agent_spawn.py` quebra quando o SDK muda a montagem do comando que inicia o agente.
- `MAESTRO_AGENTD=0` desliga o agentd; os testes automatizados já rodam assim.
- Para conferir contra o SDK real: `uv run python scripts/agentd_smoke.py` (consome a assinatura).

## Regras do projeto

- **Testes antes do código.** Escreva o teste, veja falhar, implemente, veja passar.
- **Testes automatizados nunca tocam o SDK real.** O SDK fica atrás de uma interface, e os testes usam um cliente falso (veja `backend/tests/conftest.py`).
- **Só `pnpm` no frontend.** Nunca `npx` nem `yarn`: o `npx` já criou arquivos do Yarn PnP em `frontend/` e quebrou a compilação.
- **Idiomas.** Textos da interface e documentação em português brasileiro. Código e identificadores em inglês.
- **Marca.** Não use "Claude Code" como nome na interface.
- **Segurança.** Leia a seção de segurança do [CLAUDE.md](CLAUDE.md) antes de mexer em rotas, caminhos, git ou processos: `git` só por `run_git`, caminhos sempre dentro dos projetos cadastrados, processos com argumentos em lista e sem shell.
- **Leve, não IDE.** Na dúvida entre duas soluções, a que mantém o app leve e a leitura clara. Os princípios de design estão no [PRODUCT.md](PRODUCT.md).

## Testes manuais contra o SDK real

Os scripts em `scripts/` (`sdk_smoke.py`, `agentd_smoke.py` e outros) falam com o SDK de verdade e **consomem a sua assinatura ou os seus créditos de API**. Use com moderação: poucas chamadas, prompts mínimos, modelo `haiku`, pasta temporária e `setting_sources=[]`. Dentro de uma sessão do Claude Code, remova do ambiente as variáveis que começam com `CLAUDE` antes de rodar.

## Commits

Formato: `[Tipo] Título`, em português, verbo no infinitivo, até 72 caracteres, sem ponto final. Um commit por unidade lógica.

| Tipo | Uso |
|---|---|
| `[Feat]` | Funcionalidade nova |
| `[Bugfix]` | Correção de bug |
| `[Refactor]` | Mudança sem alterar comportamento |
| `[UI]` | Mudança visual |
| `[Docs]` | Documentação |
| `[Test]` | Testes |
| `[Chore]` | Configuração, dependências, CI |
| `[Release]` | Versão pronta para lançar |

Exemplo: `[Feat] Mostrar a branch de cada worktree no menu lateral`.

## Branches

- A `develop` é a branch de integração. O trabalho parte dela e volta para ela, e é o que o mantenedor roda no dia a dia. Ela deve estar sempre pronta para lançar.
- A `main` só recebe releases. Ninguém faz commit direto nela, e ela só avança por fast-forward, a partir da `develop`.
- A branch padrão do GitHub continua sendo a `main`, para quem clona receber a versão estável.

## Pull requests

- Abra o PR contra a `develop`, não contra a `main`. O Dependabot também mira a `develop`.
- Um assunto por PR.
- Diga o que mudou e como você testou. Mudança visual pede uma captura de tela.
- CI verde antes da revisão.
- Mudanças que o usuário percebe entram no [CHANGELOG.md](CHANGELOG.md), na seção "Não lançado".

## Lançar uma versão

Para quem mantém o projeto. A versão sai da `develop`; o GitHub confere e publica.

No Claude Code, `/release` (com `patch`, `minor` ou `atual`; sem argumento, ele sugere o tipo olhando o CHANGELOG) conduz o lado local: revisa o "Não lançado" com você, carimba o CHANGELOG e o `pyproject.toml`, atualiza o `uv.lock` e, só depois do seu "ok", faz `git push --atomic origin HEAD:develop HEAD:main` do commit `[Release]`. Os dois destinos precisam ser fast-forward; ele nunca faz merge nem force push. Não espera a CI.

O push na `main` roda a CI completa. Se todos os jobs passam, o workflow `Release` (`.github/workflows/release.yml`) cria a tag anotada `vX.Y.Z` e publica a release com as notas da versão no CHANGELOG. Em seguida, `Desktop Release` (`.github/workflows/desktop-release.yml`) constrói os sidecars nativos, assina os pacotes, notariza o macOS e publica instaladores e `latest.json`. Se a CI falhar, a `main` fica com o commit `[Release]`, mas sem tag e sem release, e o app de quem instalou não oferece atualização. A correção entra na `develop` pelo fluxo normal, e um novo `/release` percebe que a versão já está carimbada e sem tag: não carimba de novo, só envia a `develop` para a `main`.

O cálculo da versão e a troca nos arquivos ficam em `scripts/release.py` (`suggest`, `check`, `prepare`, `pending` e `notes`), que também dá para rodar à mão. O `prepare` mantém `pyproject.toml`, `tauri.conf.json`, `Cargo.toml` e `Cargo.lock` na mesma versão. O passo a passo está em `.claude/skills/release/SKILL.md`.

A publicação desktop exige a variável de repositório `TAURI_UPDATER_PUBLIC_KEY` e os secrets `TAURI_SIGNING_PRIVATE_KEY`, sua senha opcional e as credenciais Apple (`APPLE_CERTIFICATE`, `APPLE_CERTIFICATE_PASSWORD`, `APPLE_SIGNING_IDENTITY`, `APPLE_ID`, `APPLE_PASSWORD` e `APPLE_TEAM_ID`). A chave privada do updater não pode ser recuperada nem publicada; sem ela, instalações antigas não aceitam as próximas atualizações. O manifesto `latest.json` só é enviado depois que todos os targets e assinaturas foram publicados.

Os scripts de `scripts/` são ferramentas de quem mantém o projeto e chamam o `git` direto; a regra do `run_git` vale para o app, não para eles.

## Usando o Claude Code para contribuir

O [CLAUDE.md](CLAUDE.md) tem as regras do projeto, e `.claude/agents/` traz três agentes prontos: `implementer` (implementa com testes antes), `reviewer` (revisa uma tarefa) e `milestone-reviewer` (revisão profunda de um conjunto de mudanças). A seção "Agentes" do CLAUDE.md lista as áreas críticas, em que a revisão de cada tarefa roda em Opus.

## Falhas de segurança

Não abra issue pública. Veja o [SECURITY.md](SECURITY.md).
