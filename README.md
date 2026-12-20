<p align="center">
  <img src=".github/imagens/conversa.png" alt="Cláudio Maestro com uma conversa aberta mostrando o diff de uma edição" width="900">
</p>

# Cláudio Maestro

**Um só regendo todos os seus projetos.**

O Cláudio Maestro é um app web local para conduzir várias sessões do Claude numa tela só. Ele roda na sua máquina, abre no navegador e conversa com o Claude pelo [Claude Agent SDK](https://code.claude.com/docs/en/agent-sdk/overview) em Python.

Nasceu de dois incômodos: a extensão do VSCode é pesada e presa a um projeto por vez, e no terminal fica difícil ler diffs, saídas de comando e saber qual sessão está esperando por você.

## Sim, isto está em português

Não, não foi engano do tradutor. O Cláudio é brasileiro: a interface é em português, a documentação também, e assim vai continuar. Aqui se escreve "commitar" sem culpa, se toma um cafezinho enquanto o agente roda os testes e se considera deploy na sexta-feira uma falta de amor-próprio.

Se você não lê português, o tradutor do navegador dá conta, e o próprio Claude também. Pull requests de quem chegou pelo tradutor são muito bem-vindos.

## O que ele faz

- **Início e Inbox.** O Início reúne o que precisa de você e o que está em andamento; a Inbox guarda as permissões, perguntas e planos que esperam por você nas conversas.
- **Todos os projetos numa tela.** Menu lateral com cada projeto, suas branches e suas conversas.
- **Busca no conteúdo.** A busca (Ctrl K) também procura no texto das conversas e abre na mensagem achada.
- **Estado de relance.** Cada conversa está rodando, esperando você ou finalizada, com ícone próprio além da cor. O que pede a sua atenção aparece primeiro.
- **Leitura confortável.** Respostas em markdown, o diff de cada edição, comandos com a saída, tabelas e blocos de código legíveis.
- **Você decide pela interface.** Permissões (permitir uma vez, sempre ou negar), perguntas do Claude e aprovação de planos. O pedido para editar mostra o diff, e "Permitir sempre" diz a regra que vai ser gravada.
- **Triagem pelo teclado.** Na Inbox, `j`/`k` movem, `Enter` abre, `a` permite e `d` nega, sem abrir cada conversa.
- **Notificações do sistema.** O navegador avisa quando uma conversa pede permissão, faz uma pergunta ou traz um plano (ligue em Preferências → Notificações).
- **Git sem sair do app.** Na tela do projeto, o painel de controle de versão do VS Code para todos os repositórios de uma vez: preparar, commitar, descartar, trocar e criar branch, mesclar (com o conflito à vista e o Claude para resolver), baixar, enviar e publicar. Ao lado, o histórico de commits no estilo do GitLens. A branch de cada repositório, inclusive worktrees, aparece no menu lateral, e o app busca a branch remota a cada 5 minutos.
- **Terminal da sessão.** Uma aba Terminal no painel da conversa abre um shell na pasta da sessão. O play nos comandos sugeridos roda o comando ali e manda a saída ao Claude, e dá para anexar trechos do terminal à mensagem.
- **Continuidade com o CLI.** As conversas ficam em `~/.claude/projects`, como no CLI e na extensão. Dá para retomar no Maestro uma conversa começada no terminal, e vice-versa.
- **Controles por conversa.** Modelo, nível de raciocínio, modo de permissão, imagens coladas, comandos `/` e menções `@`.
- **Kimi Code como alternativa.** Ligue o Kimi Code em Preferências → Conversas → Agentes e a janela de nova conversa passa a oferecer a escolha do agente: Claude Code ou Kimi Code (precisa do `kimi` instalado e logado). Modelo, raciocínio e permissões valem nas duas; Remote Control e os resumos automáticos continuam só no Claude Code.
- **Codex CLI.** Com o comando `codex` instalado e a conta configurada com `codex login`, ative o Codex em Preferências → Conversas e escolha o agente ao criar uma conversa. Defina modelos e níveis de raciocínio padrão no Maestro ou use a configuração do CLI. O app mostra o plano e os limites que o CLI informa, a versão instalada e os controles para atualizar modelos e o CLI. Cada conversa do Codex pode ser retomada pelo Maestro após uma reinicialização e mostra o contexto informado pelo Codex.
- **Comandos do Codex.** Digite `/` no início da mensagem para ver as opções. Use `/goal <objetivo>` para definir uma meta e `/goal` para consultá-la. Para pausar, retomar ou remover, use `/goal pause`, `/goal resume` ou `/goal clear`. Use `/plan <tarefa>` para planejar em modo de leitura por um turno, `/review` para revisar mudanças locais, `/review <instruções>` para orientar a revisão e `/compact` para compactar o contexto. Envie os comandos sem anexos.
  - `/model` abre a escolha de modelo. `/usage` mostra os limites da conta nesse menu. `/permissions` abre os modos de permissão com as confirmações habituais.
  - `/mention` abre a busca de arquivos com `@`. Em uma conversa aberta, `/new` abre o formulário de nova conversa no mesmo projeto e grupo.
  - `/status` mostra modelo, raciocínio, permissões, uso do contexto e pasta de trabalho. `/pwd` (ou `/cwd`) mostra apenas a pasta.
  - `/skills` lista as skills ativas, `/mcp` mostra o estado dos servidores e `/ps` lista os identificadores dos terminais do Codex em segundo plano. As consultas são locais e não entram no histórico nativo do Codex.
- **Resumo das conversas.** Um agente do próprio app pode resumir em fases o que cada conversa em andamento já fez.
- **Resumo ao voltar.** Ao reabrir uma conversa depois de um tempo, um card mostra o que aconteceu enquanto você estava fora e o que falta.
- **Temas.** Maestro (o padrão), Dracula e os filtros do Monokai, escolhidos em Preferências → Geral → Tema, com uma prévia de uma sessão aberta. Veja os [Créditos](#créditos).

O que ele não é, de propósito: IDE, editor de código, terminal geral ou árvore de arquivos.

<p align="center">
  <img src=".github/imagens/visao-geral.png" alt="Visão geral com os projetos e as conversas que esperam por você" width="900">
</p>

## Requisitos

- Linux ou macOS (no Windows não foi testado)
- [Python 3.13](https://www.python.org/) e [uv](https://docs.astral.sh/uv/)
- [Node 22.12 ou mais novo](https://nodejs.org/) e [pnpm](https://pnpm.io/installation)
- git
- Para o terminal da sessão, bash 4.4 ou mais novo, ou zsh. No macOS o bash da Apple é o 3.2, então o app usa o zsh (ou um bash mais novo do Homebrew, se houver)
- No Linux, o `zenity` (opcional) abre o seletor de pastas nativo. Sem ele, o app usa o navegador de pastas próprio
- [Claude Code](https://code.claude.com/docs) instalado e autenticado na máquina

## Instalação e uso

```bash
git clone https://github.com/vateiixeira/claudio-maestro.git
cd claudio-maestro
uv sync
pnpm --dir frontend install
uv run claudio-maestro
```

Abra **http://localhost:6660**.

Na primeira execução, e sempre que o frontend mudar (depois de um `git pull`, por exemplo), o comando compila o frontend antes de subir. Para usar outra porta: `uv run claudio-maestro --port 7000`.

As sessões do Claude e do Codex iniciadas pelo agentd continuam rodando quando o backend reinicia. Para desligar isso, use `MAESTRO_AGENTD=0`. Ao atualizar uma instalação que já tinha o agentd rodando, reinicie o daemon uma vez para que ele aceite novas conexões do Codex (veja [Atualizar](#atualizar)). O turno de um Codex que já estava rodando diretamente no backend precisa terminar antes dessa primeira atualização.

Se você roda o backend sob um gerenciador de serviços que encerra o grupo de processos inteiro (o padrão do systemd, `KillMode=control-group`), o agentd cai junto com o backend e as sessões não sobrevivem. O jeito mais simples é o serviço oficial, que já vem configurado para isso (veja [Rodar como serviço](#rodar-como-serviço)). Num serviço feito à mão, use `KillMode=process` na unit, ou rode o backend de modo que o agentd continue vivo depois dele.

Para continuar uma conversa pelo celular, ligue o chip **Remote Control** na barra de opções dela: a sessão passa a aparecer no app do Claude e em claude.ai/code, com a sua conta, e o que passa por lá vai pelos servidores da Anthropic. A escolha vale por conversa e volta sozinha depois de reiniciar o app.

## Rodar como serviço

Para o Maestro subir sozinho e voltar se cair, instale o serviço oficial. No macOS ele sobe quando você entra na conta; no Linux, também no boot, desde que rode `loginctl enable-linger`:

```bash
uv run claudio-maestro service install            # instala e já sobe (use --port para outra porta)
uv run claudio-maestro service status             # se está rodando e onde fica o log
uv run claudio-maestro service uninstall          # para e remove
```

- **Linux:** cria `~/.config/systemd/user/claudio-maestro.service`. Log: `journalctl --user -u claudio-maestro -f`. Para subir no boot sem fazer login, rode `loginctl enable-linger` (o `install` avisa quando falta).
- **macOS:** cria `~/Library/LaunchAgents/io.github.vateiixeira.claudio-maestro.plist`. Log: `~/Library/Logs/claudio-maestro.log`.

O serviço guarda o `PATH` e as variáveis `MAESTRO_*` do momento do install, exceto `MAESTRO_PORT`, `MAESTRO_DEV_PORT` e `MAESTRO_PREVIEW_PORT`: a porta do serviço vem de `--port` (ou de `MAESTRO_PORT`, no momento do install), e as outras duas são de desenvolvimento. Se instalar o Node ou o uv em outro lugar, ou mudar uma variável, rode o `install` de novo: ele reescreve o arquivo e reinicia o app, e as sessões continuam rodando. Elas sobrevivem ao reinício porque o serviço já vem configurado para isso (`KillMode=process` no systemd, `AbandonProcessGroup` no launchd). O comando só mexe no arquivo que ele mesmo criou; se já existir outro com o mesmo nome, ele recusa e avisa.

No Linux, a unit também limita a CPU das sessões, para um teste pesado ou um loop de subagentes não travar a máquina: `CPUWeight` baixo (o desktop tem prioridade em disputa) e `CPUQuota` com o teto de 60% dos núcleos. Ajuste com `MAESTRO_CPU_WEIGHT` e `MAESTRO_CPU_QUOTA` e rode o `install` de novo; quem já tinha o serviço instalado precisa fazer isso uma vez. O `MAESTRO_SESSION_NICE` é lido pelo agentd, que só passa a usar o valor novo depois de reiniciar (`kill $(cat ~/.local/share/claudio-maestro/agentd-v1.lock)` derruba as sessões em andamento; com `MAESTRO_DATA_DIR`, o arquivo fica nessa pasta).

Antes de instalar, feche o Maestro que estiver rodando no terminal: a porta precisa estar livre. Se o terminal usa outra porta (`--port 7000`), passe a mesma ao `install`.

**Se você já tem um serviço próprio.** Se existe uma unit do systemd ou um agente do launchd seu que roda o Maestro, o `install` recusa e diz qual é: dois serviços disputariam a mesma porta e a mesma pasta de dados. Desative o seu antes, para ele também não subir no próximo boot: `systemctl --user disable --now <unit>` no Linux, ou `launchctl bootout gui/$(id -u)/<label>` e remover o arquivo `.plist` no macOS. Depois rode o `install`, com `--port` se a porta não for a padrão (6660).

## Atualizar

O rodapé do menu lateral mostra a versão instalada e avisa quando sai uma versão nova. No aviso, **Atualizar agora** baixa a versão, instala as dependências, compila o frontend e reinicia o app. A página recarrega sozinha, e as sessões continuam rodando enquanto o agentd estiver ligado (o padrão). Com `MAESTRO_AGENTD=0`, o app pede confirmação antes de reiniciar e as sessões caem.

Antes de migrar o banco para uma versão nova, o app guarda uma cópia em `<pasta de dados>/backups/antes-migracao-<de>-para-<para>-<data>.db` e mantém as cinco mais recentes. Se a cópia falhar, o app não sobe e diz o motivo.

O botão funciona quando:

- o app foi iniciado com `uv run claudio-maestro` (no terminal ou pelo serviço);
- o clone está na `main` (o app faz `git pull`) ou numa tag de release (o app troca para a tag nova);
- não há arquivos versionados alterados;
- algum remoto aponta para o repositório oficial no GitHub;
- `uv` e `pnpm` estão no `PATH` do app.

Se a `main` tiver commits locais que não estão no GitHub, ou se a tag nova não continuar o commit atual, o passo Baixando falha sem mudar nada.

Se algum passo falhar, o app desfaz o que fez e continua na versão anterior. Se nem o desfazer funcionar, o aviso mostra os comandos para recuperar à mão. O log completo fica em `~/.local/share/claudio-maestro/update.log` (ou na pasta de `MAESTRO_DATA_DIR`).

Rodando num terminal, o app reinicia nesse mesmo terminal. Se o botão não estiver disponível, o aviso explica o motivo e mostra os comandos para atualizar à mão:

```bash
git pull
uv sync
pnpm --dir frontend install
```

Depois, pare o app (Ctrl+C) e rode `uv run claudio-maestro` de novo; o frontend é recompilado sozinho. Se usa o serviço, rode `systemctl --user restart claudio-maestro` (Linux) ou `uv run claudio-maestro service install` de novo.

Se a versão nova mudar o agentd e você atualizou pelo botão, um aviso no menu oferece **Reiniciar agentd**, que só fica ativo quando nenhuma sessão está aberta nele. À mão: `kill $(cat ~/.local/share/claudio-maestro/agentd-v1.lock)` (com `MAESTRO_DATA_DIR`, o arquivo fica nessa pasta), o que derruba as sessões em andamento. Ele volta sozinho na próxima sessão. Quem atualiza à mão não vê esse aviso: confira nas notas da versão se o agentd mudou.

Para saber da versão nova, o app consulta a API do GitHub (`api.github.com`) um minuto depois de subir e uma vez por dia. A requisição só lê a última release; nada sobre seus projetos ou conversas é enviado. Para desligar, use `MAESTRO_UPDATE_CHECK=0`. Também dá para acompanhar pelo GitHub: **Watch → Custom → Releases**.

### Versão do Claude e modelos novos

O app usa o `claude` instalado no sistema quando ele é pelo menos tão novo quanto o que vem embutido no SDK. Assim, modelos novos aparecem no Maestro assim que o seu Claude se atualiza, sem esperar uma versão do Maestro. No menu de modelos, **Atualizar o Claude** roda `claude update` e renova a lista. Se o Claude do sistema mudar por fora (o do terminal se atualizou sozinho, ou foi instalado ou removido), o app percebe em até 10 minutos e renova a lista de modelos sozinho. As conversas abertas continuam com a versão com que começaram e passam para a nova quando reconectam.

Para avisar quando sai um Claude novo, o app lê a última versão publicada (canal `latest`, ou `stable` se for o do seu `autoUpdatesChannel`) em `storage.googleapis.com` um minuto depois de subir e uma vez por dia, sem enviar nada seu. Se houver uma versão mais nova que a do seu sistema, o rodapé do menu lateral mostra o aviso, e um clique atualiza. Para desligar a consulta, use `MAESTRO_CLAUDE_CHECK=0`.

Sem o `claude` no sistema, o app usa o embutido. Se você roda o app como serviço, ele guarda o `PATH` do momento do `service install`: se instalar o `claude` depois, em outra pasta, rode o `install` de novo. Para forçar o embutido, use `MAESTRO_CLAUDE_CLI=bundled`. No serviço, a variável só passa a valer rodando `service install` de novo com ela exportada.

## Autenticação

O Cláudio Maestro não faz login e não guarda credenciais. Ele usa a autenticação que o Claude Code já tem na sua máquina, do mesmo jeito que o CLI usa.

Para mostrar o consumo da assinatura no menu lateral, o backend lê o token de login do CLI (`~/.claude/.credentials.json`) e consulta `api.anthropic.com`, como o `/usage` do CLI faz. O token não sai da sua máquina para nenhum outro lugar, e o app nunca o renova. No macOS, onde o CLI guarda o token no Keychain, o medidor mostra "Uso indisponível". Para desligar, use `MAESTRO_USAGE_CHECK=0`.

A Anthropic orienta que produtos de terceiros feitos com o Agent SDK usem [autenticação por chave de API](https://code.claude.com/docs/en/agent-sdk/overview) (`ANTHROPIC_API_KEY`). Escolha a forma de autenticação de acordo com os termos que valem para a sua conta.

## Configuração

| Variável | Para quê | Padrão |
|---|---|---|
| `MAESTRO_PORT` | Porta do app (e do backend, no desenvolvimento) | `6660` |
| `MAESTRO_DEV_PORT` | Porta do Vite, no desenvolvimento | `6600` |
| `MAESTRO_PREVIEW_PORT` | Porta de um segundo Vite, para ver uma worktree em desenvolvimento usando o mesmo backend (veja o `CONTRIBUTING.md`) | desligada |
| `MAESTRO_HOME` | Limite do navegador de pastas; também muda a pasta de dados padrão (`$MAESTRO_HOME/.local/share/claudio-maestro`) | sua pasta pessoal |
| `MAESTRO_DATA_DIR` | Onde fica o banco SQLite (metadados e o correio da orquestração); vale mais que o `MAESTRO_HOME` | `~/.local/share/claudio-maestro` |
| `MAESTRO_AGENTD` | Com `0`, não inicia o agentd: as sessões novas só vivem enquanto o backend viver (as que já estão num agentd ativo continuam sendo religadas) | ligado |
| `MAESTRO_UPDATE_CHECK` | Com `0`, o app não consulta o GitHub para saber se há versão nova | ligado |
| `MAESTRO_USAGE_CHECK` | Com `0`, o app não consulta o consumo da assinatura | ligado |
| `MAESTRO_CLAUDE_CHECK` | Com `0`, o app não consulta qual é a última versão do Claude (o aviso no menu lateral some) | ligado |
| `MAESTRO_REMOTE_RECONNECT` | Com `0`, não reinicia automaticamente sessões marcadas para Remote Control no início ou após falhas. Não impede mensagens ou ativação manuais. Use `0` em cópia do banco | ligado |
| `MAESTRO_CLAUDE_CLI` | `bundled` faz o app usar sempre o Claude embutido no SDK, em vez do instalado no sistema | escolhe sozinho |
| `MAESTRO_CPU_WEIGHT` | Peso de CPU do serviço systemd, de 1 a 10000: em disputa, o desktop e o navegador passam à frente das sessões. Só vale no serviço, depois de rodar `service install` | `20` |
| `MAESTRO_CPU_QUOTA` | Teto de CPU de todas as sessões somadas, no serviço systemd: `auto` (60% dos núcleos, no mínimo 1), `off` ou um percentual (`800` = 8 núcleos) | `auto` |
| `MAESTRO_SESSION_NICE` | Incremento de `nice` sobre a prioridade com que o agentd roda, limitado a 19, para cada processo do Claude (se o backend já roda com `Nice=5`, as sessões ficam em 15); `0` desliga. Vale também fora do systemd e no macOS | `10` |
| `CLAUDE_CONFIG_DIR` | Pasta de configuração do Claude Code | `~/.claude` |

As portas precisam estar entre 1024 e 65535, fora de 6665 a 6669 (os navegadores bloqueiam essas). O app escuta só em `127.0.0.1`, sempre.

O comando que abre arquivos no editor (padrão: `code`) fica nas Preferências do app.

Em **Preferências → Geral → Pasta do Claude**, escolha uma pasta como `~/.claude-api` para trocar **somente a autenticação**, mantendo conversas, projetos, preferências e histórico atuais. Use um caminho absoluto ou `~/...` dentro da sua pasta pessoal (ou `MAESTRO_HOME`). A pasta alternativa deve conter a chave de API em `settings.json`, no campo `env.ANTHROPIC_API_KEY`, ou um `apiKeyHelper` configurado. O app não importa hooks, plugins ou outras configurações dessa pasta e não altera seu login original.

Clique em **Salvar pasta** e reinicie o Maestro. Os novos processos usam a autenticação escolhida; processos de conversas que sobreviveram ao reinício mantêm a autenticação anterior até serem encerrados e abertos novamente. O indicador de consumo da assinatura fica desligado enquanto uma fonte alternativa estiver selecionada, pois ele não representa a cobrança da API. **Usar pasta padrão** e reiniciar restaura a autenticação original.

A escolha guarda apenas o caminho em `claude-profile.json` na pasta de dados do Maestro. `CLAUDE_CONFIG_DIR`, o banco e o histórico continuam nos caminhos originais: nenhuma conversa é movida ou copiada. Se a pasta escolhida for removida e impedir a inicialização, restaure essa pasta ou remova apenas `claude-profile.json` para voltar ao padrão.

## Comando `maestro`

O processo do agente (Claude, Codex ou Kimi) de uma sessão iniciada a partir desta versão já tem o comando `maestro` no `PATH`; o terminal da sessão e os processos que o agentd manteve de antes da atualização não têm. Ele fala com o Maestro que está rodando por um socket local (sem rede). O subcomando mais simples é o `status`:

```bash
maestro status           # o Maestro responde? qual runtime e versão? quem está chamando?
maestro status --json    # a resposta inteira numa linha de JSON
maestro status --full    # o resultado completo, indentado
```

Dentro de uma sessão, o `status` diz de qual sessão e projeto vem a chamada. Fora delas, o comando fica na pasta de dados e funciona pelo caminho completo: `~/.local/share/claudio-maestro/bin/maestro status` (ou `$MAESTRO_DATA_DIR/bin/maestro`). Com o Maestro desligado, ele avisa e sai com código 3.

### Bots e GitHub

Para acompanhar um pull request, abra o chat de um bot e peça, por exemplo, “Acompanhe o PR equipe/projeto#42 e me avise quando o CI terminar”. O Maestro usa a conta do GitHub CLI (`gh`) deste computador. Confira a conta nas configurações do bot, em **GitHub**. Para conectar, instale o GitHub CLI, rode `gh auth login` no terminal e clique em **Verificar de novo**.

O bot pode acompanhar um PR, uma issue ou uma execução específica do GitHub Actions. O Maestro consulta o GitHub enquanto está ligado e retoma a leitura ao iniciar. Em geral, verifica PRs abertos a cada dois minutos. Muitos alvos, limites da API e períodos de pausa podem atrasar a leitura. A tolerância de cada automação decide se um evento antigo ainda deve abrir uma conversa.

Dentro do chat, o bot pode usar estes comandos.

```bash
maestro bot connectors
maestro bot connectors --offer github
maestro automations trigger-options --bot Ana
maestro automations watch-pr equipe/projeto#42 --bot Ana --for 2h
```

A resposta final fica no chat. Quando um evento de PR ou issue inicia o turno, o bot pode publicar ali com `maestro bot reply`. Comentários e revisões saem pela sua conta com a assinatura do bot. O comando também aceita reações. Para consultar os filtros e prazos, use `maestro skills get automations`.

### Orquestração

Com `maestro orchestration`, uma sessão coordena outras: cria um Run, divide o trabalho em Tasks, abre workers (cada um numa conversa nova, na pasta do projeto ou numa worktree em `<repo>/.claude/worktrees/`), troca mensagens com eles e recebe o relato quando terminam ou param. O correio chega às conversas como mensagem nova, sem nunca entrar num turno em andamento, e as conversas dos workers aparecem no app como qualquer outra.

Você não precisa decorar os comandos: peça ao Claude para orquestrar a tarefa. O guia que os agentes seguem sai de

```bash
maestro skills get orchestration
```

#### O que você vê e faz no app

- **Dock de workers.** No chat do coordenador, acima do campo de mensagem, uma pílula resume os workers: "2 rodando", "1 precisa de você" ou "1 falhou" (o pior caso aparece primeiro). Ela abre a lista, com uma linha por worker: o ponto de estado, o título da Task, o agente e o que ele está fazendo. O título leva à conversa do worker. **Parar** encerra um worker (vale também para um que você mantém aberto) e **Limpar** tira da lista uma falha; "Limpar falhas" tira todas. Workers parados por você saem da lista, e as falhas ficam por 4 horas. A lista fecha com Esc ou com um clique fora dela.
- **Aprovações.** Quando um worker pede permissão para uma ferramenta, o cartão aparece no chat do coordenador, com a ferramenta, o detalhe do pedido, a Task e o motivo, se houver. **Permitir** e **Negar** respondem ao worker sem você abrir a conversa dele. Vários pedidos viram uma fila: o mais antigo fica na frente e os outros esperam atrás de "n mais esperando você". Vale a primeira resposta: se o coordenador já respondeu (quando a opção abaixo está ligada) ou outra tela chegou antes, o cartão some com o aviso "Já respondido".
- **Correio de agente.** As mensagens que os agentes trocam aparecem numa linha compacta, sem balão, com o remetente (o coordenador, um worker ou a Task) e as primeiras linhas; a seta abre o texto inteiro. Um aviso discreto marca o início de cada worker ("Worker iniciado", com um atalho para abrir a conversa) e cada aprovação ("Você permitiu Bash para Limpar a pasta" ou "O coordenador negou Bash para Limpar a pasta", com o motivo dele embaixo), no ponto da conversa em que aconteceram.
- **Faixa do worker.** Na conversa de um worker, uma faixa no alto mostra de qual coordenador ele é e quando a conversa fecha. Por padrão o worker fecha sozinho 2 minutos depois de terminar, com a contagem regressiva à vista. **Manter aberta** cancela o fechamento e **Permitir fechar sozinha** o devolve. Se o worker voltar a trabalhar, a contagem recomeça quando ele terminar de novo.
- **Barra lateral.** A conversa de um worker ganha uma marca ("Worker de orquestração"). Ela só chama a sua atenção, na lista "Precisa de você" e nas notificações, quando pede permissão para uma ferramenta; fim de turno, erro, pergunta ou plano de um worker ficam para o coordenador, que recebe o aviso.
- **Preferências → Orquestração.** Reúne:
  - a profundidade de workers aninhados (de 1 a 99; 1 mantém a árvore de agentes plana);
  - fechar os workers que terminaram, depois de 2 minutos (ligado por padrão);
  - deixar o coordenador aprovar permissões dos workers (desligado por padrão: o coordenador só pode negar, e você continua vendo Permitir e Negar);
  - a skill de orquestração, que ensina os agentes a usar `maestro orchestration`: o botão instala ou reinstala em `~/.claude/skills/maestro-orchestration/SKILL.md` e a tela mostra o caminho.

  As opções valem ao mudar, sem botão Salvar.

## Segurança

O app executa comandos na sua máquina pelo Claude, então qualquer site aberto no seu navegador é uma ameaça a ele. Por isso ele escuta só em `127.0.0.1`, recusa `Host` e `Origin` de fora, não libera CORS, exige um cabeçalho próprio em toda chamada à API e só aceita caminhos dentro dos projetos cadastrados.

Não exponha o app na rede. Detalhes e como relatar uma falha em [SECURITY.md](SECURITY.md).

## Limitações

- Interface só em português.
- Windows não testado.
- Acesso só local, por uma pessoa.
- O painel de git não roda hooks do repositório nem assina commits, e fica só para leitura em repositórios com Git LFS ou outro filtro. Rebase, stash e envio forçado ficam com o terminal.

## Contribuindo

Veja [CONTRIBUTING.md](CONTRIBUTING.md). O que pode vir pela frente está no [ROADMAP.md](ROADMAP.md), e o que mudou em cada versão no [CHANGELOG.md](CHANGELOG.md).

## Créditos

Os temas de cores da interface usam as paletas de outros projetos. O Cláudio Maestro não é afiliado, endossado nem patrocinado por eles, e os nomes pertencem aos seus donos.

- **[Dracula](https://draculatheme.com/)**: paleta do tema Dracula, criado por Zeno Rocha e mantido pela comunidade Dracula, sob licença MIT. Os valores foram conferidos em [dracula/visual-studio-code](https://github.com/dracula/visual-studio-code).
- **[Monokai](https://monokai.pro/)**: os filtros Pro, Machine, Octagon, Ristretto e Spectrum do Monokai Pro e o Monokai Classic, criados por Wimer Hazenberg. O Monokai Pro é um produto da Monokai; este projeto usa só os valores de cor das paletas, sem copiar arquivos do tema. Os valores foram conferidos em [loctvl842/monokai-pro.nvim](https://github.com/loctvl842/monokai-pro.nvim) (licença MIT).

Alguns tons de texto secundário foram clareados para manter o contraste mínimo de 4,5:1 (WCAG AA). Os desvios estão comentados em `frontend/src/themes.css`.

## Licença

[MIT](LICENSE).

O Cláudio Maestro é um projeto independente. Não é afiliado, endossado nem patrocinado pela Anthropic. Claude é marca registrada da Anthropic, PBC.
