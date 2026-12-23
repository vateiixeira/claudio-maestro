# Changelog

Mudanças que quem usa o app percebe. Formato inspirado no [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/); versões seguem o [Versionamento Semântico](https://semver.org/lang/pt-BR/).

## [Não lançado]

### Adicionado

- As sessões ganham o comando `maestro`: `maestro status` mostra se o Maestro responde, o runtime, a versão e quem está chamando (a sessão e o projeto, ou você). Fora das sessões, use o caminho completo, `~/.local/share/claudio-maestro/bin/maestro`. Nada novo escuta na rede: o comando fala com um socket local só do seu usuário.
- O comando `maestro` ganha `maestro orchestration`, com que as sessões coordenam outros agentes: Runs (`run-create`, `run-use`, `run-current`, `run-list`, `run-show`), Tasks (`task-create`, `task-list`, `task-update`), gates de decisão (`gate-create`, `gate-resolve`, `gate-list`), correio entre agentes (`send`, `check` com `--wait`, `inbox`, `reply`, `ask`), `dispatch`, `dispatch-show` e `reset`. A saída curta traz `nome=valor`, `--json` devolve uma linha e `--full` o texto completo. `maestro skills get orchestration` imprime o guia para os agentes. O guia avisa que o worker herda o modo de permissão da conta (menos `plan`, que vira `default`) e que, com `auto` ou `bypassPermissions`, ele nunca pede permissão. O correio chega às conversas como mensagem: se a conversa está ociosa, abre um turno com a mensagem (várias juntas, da mais antiga para a mais nova); se está em turno, esperando uma decisão ou parada no limite de uso, espera e sai uma mensagem por turno, sem nunca entrar no turno em curso. Conversa finalizada ou descartada não é reaberta pelo correio: ele sai quando você a reabre. Os workers também: `worker-start` abre uma conversa nova para a Task (na pasta do projeto, numa worktree existente ou numa worktree nova em `<repo>/.claude/worktrees/<nome>`, a partir do HEAD de quem coordena ou do repositório), entrega o preâmbulo e espera o primeiro turno; `worker-show`, `worker-read`, `worker-list`, `worker-stop`, `worker-abandon`, `worker-release` e `worker-keep-open` acompanham e encerram o trabalho. Uma mensagem de status, dispatch ou handoff a um worker que já terminou vira uma Task nova na mesma conversa (reaberta se preciso) ou, sem histórico para retomar, numa conversa nova com o contexto anterior; `send --interrupt` interrompe o turno em curso do worker. O processo de um worker abre sem as ferramentas que perguntam à pessoa ou abrem o plano (`AskUserQuestion` e `EnterPlanMode`), inclusive quando a conversa é reaberta ou retomada enquanto é worker, também em `bypassPermissions`; uma conversa que já estava aberta e passa a ser worker recebe a recusa dessas duas ferramentas, que o CLI só consulta fora do modo `bypassPermissions`. O worker pergunta ao coordenador com `maestro orchestration ask`. O Maestro acompanha as conversas dos workers e avisa o coordenador quando uma para: o turno terminou sem `worker_done` (depois de 1,5 s de silêncio, uma vez por repouso, e sem repetir enquanto o coordenador não escrever ao worker), erro de requisição, processo que saiu (uma mensagem o reinicia), pedido que precisa de uma pessoa, limite de uso (com lembrete a cada 30 minutos, até 5) e 10 minutos sem progresso, sem parar nada. Se você finaliza a conversa de um worker que ainda não relatou, o Dispatch dele falha. Quando uma tarefa deixada em segundo plano termina e a conversa fica ociosa, o próprio worker é acordado. Depois de um reinício, os workers cuja conversa não voltou são avisados uma vez. Toda falha agora sai numa linha `erro: <código>: <mensagem>`.
- O app ganha as telas da orquestração. No chat do coordenador, um dock com a pílula e a lista dos workers (Parar e Limpar), os pedidos de permissão dos workers com Permitir e Negar (vale a primeira resposta) e o correio entre agentes em linhas compactas, com os registros de início e de aprovação. Na conversa do worker, uma faixa mostra o fechamento automático, 2 minutos depois de terminar, e o botão Manter aberta. Na barra lateral, o worker ganha uma marca e só chama a atenção quando pede permissão. Preferências → Orquestração define a profundidade de workers aninhados, o fechamento automático, se o coordenador pode aprovar permissões dos workers (desligado por padrão: ele só nega) e instala a skill de orquestração em `~/.claude/skills`.
- Bots, colegas de IA que vivem numa pasta própria com a alma (`SOUL.md`), a memória (`MEMORY.md`) e as skills deles, e conversam pelo app. A barra lateral ganha a seção Bots, com a linha de cada bot (mascote, estado, não lidos e o que precisa de você), o menu de contexto (renomear, pausar, silenciar, configurações, apagar), a busca, a ordenação e o cartão "Seu colega de IA" para começar. O diálogo Novo bot escolhe imagem, cor de fundo e nome. Os chats de bot aparecem em "Conversas abertas" com o mascote e o nome do bot, nunca sob um projeto.
- Página do bot: o Home Chat ao centro e um painel lateral com Início (o bot e o que precisa de você: permissões e perguntas do chat ou dos workers dele) e Conversas (os chats laterais, abertos e fechados), que vira gaveta em telas estreitas. Um bot pausado mostra a faixa "Pausado" com Retomar e desliga o campo de mensagem. No chat do bot, linhas próprias marcam o início de cada conversa, as notas do bot, as atualizações da memória e os pedidos entre bots.
- Configurações do bot, no painel da página: imagem e nome, modelo e raciocínio, permissões ("Igual às conversas" ou um modo próprio), pausar, quando um item conta como parado, notificações (silenciar ou escolher entre permissão, tarefa concluída e falha) e apagar. Ali também ficam a alma, com leitura e edição e aviso quando o arquivo muda no disco; a memória, com "O que sabe" (lembrar, editar, esquecer) e o histórico com desfazer; e a lista das skills do bot. Preferências → Bots liga os bots, define se o app pergunta antes de um novo Home Chat e abre as configurações de cada bot.
- Itens dos bots na tela. O Início do bot mostra o quadro de itens em grupos (Precisa de você, Em andamento, Aguardando, Planejado, Adiados, Parados e Fechados), com filtro por chat e por "Só precisa de você", seleção com "Mover para", adiar (mais tarde hoje, amanhã, segunda, em uma semana ou um horário escolhido), "Espera o quê?" e "Cancelar todos" nos parados. A página do item traz o cabeçalho com status e adiar, a descrição, a Atividade, os comentários com imagens, os links e os workers ligados ao item (com o botão de parar), e as perguntas do bot com respostas rápidas pelas teclas 1 a n. O `#N` das notas do chat abre o item.
- Inbox: os itens que precisam de você aparecem junto das conversas, com o mascote e o nome do bot, e abrem num painel onde dá para responder sem sair da Inbox. O contador da Inbox soma esses itens, e o aviso "{bot} perguntou a você" abre o item.
- Bots: o correio entre agentes alcança os bots. `maestro orchestration send --to bot:<nome>` entrega um handoff ou uma pergunta ao Home Chat do bot (ou a um chat lateral com `--chat <chat:id>`, ou a um novo com `--chat new`); a resposta do bot volta à conversa de quem pediu, e quem pediu é avisado quando o bot termina o turno sem responder a um handoff, falha, é pausado ou apagado antes de ler. Um bot pausado segura o correio dos outros agentes até ser retomado.
- Bots agendam lembretes, esperas e tarefas recorrentes com `maestro automations`, e automações rodam prompts em projetos numa agenda.
- Bots olham por conta própria o que espera por você e deixam Sugestões, e arrumam a memória toda noite, com desfazer.
- Automações ganham telas: grupo no painel do bot, linhas e cartão de revisão no chat, e a página Automações com detalhe, histórico e editor. Bots e Automações ganham atalhos no trilho do menu lateral.
- Bots ganham as telas das rotinas: Sugestões com contador na barra lateral, Look around e manutenção da memória nas configurações, revisão da arrumação com desfazer.
- Bots acompanham PRs, issues e execuções do GitHub Actions pelo `gh` deste computador. Nas configurações do bot, veja a conta conectada e o que ele acompanha. O chat mostra o link de origem. O comando `maestro bot reply` publica comentários e revisões com a assinatura do bot ou envia uma reação pela conta conectada.
- Ao criar um bot, escolha o projeto em que ele vai trabalhar, ou nenhum para um bot genérico. Dá para trocar depois nas configurações do bot. Com o projeto e a identidade definidos, a primeira mensagem do bot já diz o que ele entendeu e pergunta se pode começar.
- `maestro repo list` mostra os repositórios git nas subpastas de cada projeto, para os bots iniciarem workers no lugar certo.
- Em janelas estreitas, o menu lateral de Bots e Automações fica recolhido. Use “Abrir navegação” para acessar o menu e Esc para voltar à página.
- O Codex ganhou atalhos para modelo (`/model`), permissões (`/permissions`), limites da conta (`/usage`), arquivos (`/mention`) e nova conversa (`/new`). Consulte a sessão com `/status`, `/pwd`, `/skills`, `/mcp` e `/ps`.
- A pergunta que um bot faz num item aparece também no chat, num cartão no fim da conversa, com as opções e a resposta livre. Responder ali vale o mesmo que responder na página do item, e o campo de mensagem continua livre.
- O leitor de arquivos toca vídeo e áudio, mostra PDF e lista o conteúdo de pastas. Nas páginas HTML com script, o botão "Rodar scripts" roda a página isolada do Maestro e com os pedidos à internet bloqueados.
- As conversas que um bot inicia sozinho (workers e rondas de automação) aparecem só na seção Bots do menu lateral, com o estado de cada uma, e não mais em "Conversas abertas". Se uma delas pede permissão ou resposta, aparece mesmo com o bot recolhido.
- A conversa, inclusive o chat de um bot, mostra a data de cada trecho ("Hoje", "Ontem", "Segunda-feira, 21 de dezembro"), inclusive no que chega sozinho de um dia para o outro.

### Alterado

- Visual novo em todas as telas, com uma função para cada cor: marfim para agir e selecionar, âmbar só para o que espera você. Projetos, bots e agentes ganham emoji e cor próprios, iguais em todo lugar.
- As telas principais passam para o topo, com a busca (Ctrl K) e o botão Criar sempre à vista. No celular, ficam numa barra inferior, e os diálogos sobem de baixo.
- A conversa tem cara de chat: as suas mensagens ficam à direita, em balão, e as respostas à esquerda, com o rosto, o nome e a hora de quem responde. Mensagens seguidas ficam juntas, e as que esperam na fila aparecem depois do trabalho em curso, só no contorno. Código e tabelas usam a largura toda da coluna, que ficou mais estreita em telas grandes. Cada resposta traz uma pauta do que foi feito nos horários reais, recolhida numa linha que abre ao toque. Pedidos anteriores e respostas longas ficam dobrados. A linha junto do campo diz o que está rodando e há quanto tempo, com o botão Parar.
- Uma conversa vazia traz exemplos de pedido, as mensagens ganham separador por dia e um envio que falhou pode ser usado de novo.
- Início mostra a pauta do dia: quem trabalhou, quando, e quem espera você.
- Caixa, Conversas, Entregas, Projetos, bots e Automações guardam busca e filtros no endereço. Recarregar, voltar ou copiar o link mantém a tela.
- Finalizar, descartar, renomear, adiar ou esquecer um fato acontece na hora e oferece Desfazer. Cancelar todos os itens parados de um bot continua pedindo confirmação, porque o bot é avisado na hora.
- A alma, a memória e os textos longos dos bots abrem por trechos, e dá para editar só um deles.
- Cor e emoji do projeto mudam pela marca no cabeçalho dele.
- Preferências ficam em nove assuntos, e a barra de salvar só aparece quando algo mudou.
- Na interface, Inbox vira Caixa, Home Chat vira Conversa principal, worker vira ajudante e Look around vira Ronda.
- "Espera você" passa a contar o mesmo em todas as telas: pedido, erro ou resposta que você ainda não viu, com os bots incluídos. O que só terminou de responder aparece como "Já respondeu", com outro sinal, no lugar de "Sua vez". O Início do bot lista também as conversas dele com resposta não lida ou que pararam com erro.
- No fechamento, "Falta ação sua" vira "Passo seu para fechar", sem a cor de quem espera você.
- O bot traz para a Conversa principal o que acontece nas automações dele: comenta cada resultado com novidade e mostra ali as perguntas e os pedidos de permissão. A conversa de cada execução deixa de contar como "espera você". Para receber só a nota, desligue "Deixar o bot reagir" na automação.

### Removido

- Removida a organização de agentes (agentes, tarefas, rotinas, decisões e avisos), e com ela as telas Agentes e Tarefas, o pedido pelo Início ("O que vamos resolver?"), a aba Organização do projeto, a aba GitHub e a preferência "Avisos dos agentes" das Preferências. Uma nova, baseada no Orca, vem nas próximas versões. As conversas que eram de agentes e estavam em "Sem perguntas" voltam ao modo padrão.
- Removidas as variáveis `MAESTRO_ROUTINES_SCHEDULER` e `MAESTRO_HOOKS_PORT`, e com elas o receptor de webhooks do GitHub e a consulta dos comentários de PR.

### Corrigido

- Uma mensagem enviada a um worker ocupado não some mais em silêncio quando ele relata antes de lê-la: ela vira a próxima Task dele, e o relato avisa o coordenador em qual Dispatch ele continua. A Task só conta como começada quando o próprio briefing entra na conversa, e o que for escrito para ela espera por isso. Se ela não puder começar (o worker foi parado, abandonado ou finalizado, a worktree falhou, ou o app reiniciou antes da entrega), o coordenador recebe um aviso com as mensagens que ficaram sem ler.
- A resposta a um worker que já encerrou vai para quem ainda a lê: a Task em que ele continua ou o coordenador dele. A resposta de um bot não se perde mais nesse caso. Responder a um relato, ou quando ninguém mais lê, é recusado com a indicação de usar `send`.
- `maestro orchestration worker-show` e `worker-list` não quebram mais com um worker que ainda está começando, cujo início é incerto ou que já terminou.
- `maestro orchestration send` a um worker que já terminou mostra o recibo da Task de follow-up. Antes, a Task era criada, mas o comando saía com erro, ou desistia em 30 segundos se o worker ainda estivesse encerrando o turno.
- Quando o Claude troca de modelo sozinho (filtro de segurança ou modelo indisponível), a conversa agora avisa, tira o trecho que ele retirou e, se a troca vale para a sessão, mostra o modelo em uso com o botão "Voltar para" o modelo de antes. Os erros do modelo passam a trazer também a explicação enviada pelo Claude.
- Em "Conversas abertas", o grupo de um bot mostra quantas conversas dele estão trabalhando, inclusive os workers que ele iniciou. Antes, o bot parecia parado ali enquanto a seção Bots dizia "1 trabalhando".
- A prévia de um arquivo HTML da conversa agora mostra as imagens, os vídeos, os estilos e as fontes que estão na pasta dele, e os links da página abrem em outra aba. Antes, as imagens apareciam quebradas e clicar nelas não fazia nada.
- O link para um arquivo citado com caminho incompleto (comum em projetos com vários repositórios) ou de uma worktree já removida agora abre o arquivo certo. Se houver mais de um com esse caminho, você escolhe na lista. Quando não dá para abrir, a tela diz o motivo: não existe mais, era temporário ou está fora dos projetos.
- As conversas reconhecem mais formatos de caminho (`arquivo.py:35–45`, `arquivo.py:3,7-9`, `file:///…`, `Dockerfile`) e deixam de criar links para o que só parece arquivo, como `127.0.0.1:5173` e `okhttp/4.12.0`.
- Links para arquivos em subpastas do scratchpad da conversa agora abrem.
- Bots e workers são orientados a salvar dentro do projeto as páginas, os relatórios e as capturas que você vai abrir. Antes, um worker podia salvar ao lado do projeto, e o link não abria no Maestro.
- O link que um bot escreve para um item dele agora abre o item na página do bot. Antes, clicar não fazia nada.
- O menu `/` das conversas do Claude agora sugere `/goal` quando o CLI instalado oferece o comando.
- As alterações de um arquivo continuam abertas quando o app relê o estado do Git. Antes, a janela podia fechar sozinha.
- Subir na conversa enquanto o agente trabalha não puxa mais de volta ao fim, e a barra de pedidos mantém o pedido que você escolheu.
- No celular, o nome do modelo e as outras opções da conversa aparecem inteiros ao lado do campo, e os textos de exemplo das buscas cabem na tela.
- O menu `/` do Codex agora sugere `/goal`, `/plan`, `/review` e `/compact` em conversas novas e abertas. Use `/goal <objetivo>` para definir uma meta, `/goal` para consultar e `/goal pause`, `/goal resume` ou `/goal clear` para pausar, retomar ou remover.
- A tela não pula mais quando chega um turno novo, como o resultado de uma automação do bot, enquanto você lê uma resposta longa mais acima: ela só se recolhe depois que você volta ao fim e a conversa segue.

## [0.14.0] - 2026-12-14

Codex CLI e Kimi Code como provedores de conversa, estado "Em segundo plano" e avisos de conversa parada, e sessões encerradas que agora fecham os processos e limpam os temporários.

### Adicionado

- Codex CLI como provedor de conversas. Preferências → Conversas permite ativar a integração e escolher modelo, raciocínio e modo de permissão padrão. Nas conversas, dá para alterar essas opções, aprovar ferramentas, usar o modo de plano e acompanhar o uso de contexto. A integração retoma a sessão nativa ao reabrir a conversa e mostra o plano, os limites da conta, o catálogo de modelos e as opções de atualização do CLI.
- Kimi Code como provedor de agente, junto do Claude Code. Em Preferências → Conversas → Agentes, ligue o Kimi Code (precisa do comando `kimi` instalado e logado); a janela de nova conversa passa a mostrar a escolha do agente, e cada conversa nova pode rodar com um deles. Nas conversas do Kimi, modelo, raciocínio e permissões valem como no Claude (os modos viram default, plan, auto e yolo do Kimi), as permissões de ferramentas aparecem nos cartões de sempre e a conversa é retomada pelo próprio Kimi depois de fechada ou de um reinício do app. Remote Control, resumo de contexto e os resumos do agente de resumos continuam só no Claude Code.
- Estado "Em segundo plano" para a conversa que terminou o turno mas ainda tem comando, Monitor ou subagente rodando. A linha mostra o que roda ("2 comandos · 1 subagente · desde 14:05") e a conversa entra em "Em execução", não em "Sua vez".
- Conversas com agendamento (CronCreate, ScheduleWakeup, `/loop`) ganham um selo com a quantidade e, na dica, o horário e o pedido de cada um.
- Avisos de conversa que pode estar travada: "Comando há N min" quando um comando em primeiro plano passa de 10 minutos, e "Parece parada" quando o Claude fica 5 minutos sem responder depois do resultado das ferramentas, com um botão Interromper acima do campo de mensagem. Na faixa de subagentes, um subagente sem atividade há 10 minutos mostra "Sem sinal há N min".

### Alterado

- A escolha de modelo do Claude mostra só os apelidos (Padrão, Opus, Fable, Sonnet, Haiku). As versões antigas que o CLI ainda lista, como Opus 4.8 ou Sonnet 4.6, saem da lista quando um apelido da mesma família já aponta para uma versão igual ou mais nova.
- O menu lateral reúne os atalhos num trilho e mostra as conversas abertas logo abaixo de Nova e Busca. Cada conversa ocupa uma linha, com o estado ou horário no canto direito. Os nomes das etiquetas aparecem na dica do ícone, e os limites de uso ficam sempre visíveis no rodapé.
- Conversas novas do Codex sem título recebem um nome gerado a partir do primeiro pedido. A primeira mensagem serve de título provisório e os nomes escolhidos manualmente são preservados.
- O agentd mantém o turno do Codex rodando quando o backend do Maestro reinicia e restaura as aprovações pendentes. A mudança exige atualizar o daemon uma vez.
- O painel Alterações das conversas do Codex mostra os arquivos de cada edição concluída durante o turno, com as contagens de linhas que o Codex informou.
- O menu Plano também encontra planos em `docs/plans/`, em pastas de agentes como `.codex/plans/` e em arquivos do projeto como `ROADMAP.md`, com progresso a partir das caixas de tarefa do Markdown.
- Nas conversas do Codex, o chat acompanha os blocos de execução conforme aparecem para quem já está no fim da conversa.
- Nas conversas do Codex, o contexto explica que a medição vem da última chamada do modelo e inclui tokens em cache. As ações mostram os arquivos envolvidos nas edições e distinguem chamadas de colaboração dos cartões de subagentes.
- Nas conversas do Codex, os eventos reais de subagentes agora aparecem como cartões com estado, modelo e atividade, e as chamadas repetidas de espera deixam de parecer execuções de agentes.
- Conversas do Codex fechadas abrem com o histórico completo de uma vez, lido do arquivo que o Codex guarda em `~/.codex/sessions` (inclusive o de chats compactados), sem redesenhar mensagem por mensagem nem ligar um processo só para isso. O uso de contexto também aparece na hora. Se o arquivo não for encontrado ou não puder ser lido, o Maestro volta a recuperar a conversa pelo Codex, como antes.
- Uma sessão descartada agora é encerrada de fato uma hora depois do descarte: o turno em andamento, os subagentes, o que roda em segundo plano e o terminal dela. Antes o processo podia ficar aberto indefinidamente. Nessa hora dá para voltar atrás tirando a marca ou mandando mensagem. Numa sessão de agente, descartar cancela na hora a execução aberta, como o botão Cancelar: o turno é interrompido e o agente fica livre. Só o processo espera a hora.
- Finalizar uma conversa fecha o processo imediatamente, sem esperar a limpeza por inatividade. Reabrir e enviar uma mensagem retoma o histórico normalmente. No fechamento, só o que dá para reconstruir sai do scratchpad (temporários do pytest, `venv`/`.venv` e qualquer pasta com `pyvenv.cfg`, `node_modules` e pastas de cache); imagens, relatórios, dados e builds ficam preservados.

### Corrigido

- O Claude deixava em `/tmp/claude-<uid>/` uma pasta por conversa (scratchpad e tarefas), que nunca era apagada e, onde o `/tmp` é memória, chegava a gigabytes. Agora o Maestro apaga a pasta inteira de uma conversa dele que não está rodando e ficou 24 horas sem mudanças (varredura a cada hora; `scratchpad_retention_hours` e `scratchpad_sweep_interval_seconds` nas configurações). Conversas do CLI fora do app não são tocadas. Links antigos para arquivos do scratchpad passam a mostrar "Arquivo indisponível nesta máquina".
- Referências de visualizações do Codex aparecem com o título e abrem o HTML no leitor, inclusive quando o arquivo está em uma subpasta de artefatos.
- Caminhos de arquivos nas respostas do Claude e do Codex abrem no Maestro, inclusive arquivos do projeto, do scratchpad da própria conversa do Claude e os gerados em `sandbox:/mnt/data/`. Imagens aparecem na conversa, e o leitor mostra imagens, HTML e texto mesmo com extensões incomuns, com prévia em outra aba para HTML e imagens. O arquivo original fica disponível para baixar.
- Um subagente rodando em primeiro plano não aparece mais como interrompido quando um comando em segundo plano da mesma conversa termina.
- A pasta de dados e o banco passam a ser só seus (`700` e `600`; antes o `maestro.db` ficava legível por outros usuários), e o app recusa uma pasta de dados ou um agentd de outro usuário.
- "Ver saída do git" esconde tokens (GitHub, Anthropic, Slack, `Bearer`) e caracteres invisíveis, e mostra só a última versão das linhas de progresso.
- Uma conversa com agendamento não é mais encerrada por inatividade, o que cancelava os agendamentos.
- Uma conversa cujo turno já tinha terminado no arquivo da conversa não aparece mais como "Interrompida" depois de um reinício.
- Ao terminar uma sessão, os processos que o Claude deixou rodando (servidores, watchers) também são encerrados. Vale depois de o agentd reiniciar.

## [0.13.0] - 2026-11-18

Redesenho de quase todas as telas: Projetos, Conversas, Início, Painel, Inbox, Organização, Git, Preferências e a conversa da sessão ganham um visual mais limpo e leitura mais rápida. Também corrige conversas paradas que voltavam como não lidas e comandos que pareciam rodando depois de terminar.

### Adicionado

- Nas Preferências, a aba Etiquetas ganhou uma linha para criar etiqueta, com paleta de cores, e o botão "Apagar as N sem uso".
- Na aba Notificações, "Ouvir" toca o bipe de aviso e uma prévia mostra como o aviso aparece.

### Alterado

- Na conversa, Marcar, Finalizar e Descartar viram um grupo compacto com ícones, "Próxima" ganhou destaque laranja com o número numa bolinha e os botões do terminal e dos Detalhes ficaram mais discretos.
- A barra "Turno N de M", o botão Copiar das respostas e os avisos da conversa seguem o novo visual: setas e Copiar sem borda, e avisos como uma linha no trilho, sem caixa.
- As etiquetas aparecem com fundo suave na cor delas e um ponto de cor cheia, em vez de fundo sólido.
- Projetos virou uma tabela com branch, arquivos alterados e última atividade, separada em "Ativos hoje" e "Parados". Alterações paradas há mais de dois dias aparecem em destaque.
- A janela de nova conversa dá destaque ao pedido: projeto, agrupador e branch numa linha acima, imagem, ditado, modelo, raciocínio e permissões numa barra dentro do campo, e o título opcional abaixo.
- O seletor de etiquetas do painel de detalhes virou um campo com as etiquetas marcadas como chips, busca, contagem de uso e criação com paleta, tudo pelo teclado.
- Na aba Etiquetas das Preferências, renomear e trocar a cor salvam na hora, a lista vem ordenada por uso e as etiquetas sem uso ficam num grupo à parte.
- O seletor de tema mostra seis cores reais de cada tema, quatro temas por linha.
- A aba Agente de resumos mostra as regras como frases, com a chave de ligar e "Rodar agora" no topo.
- A aba Notificações organiza as opções em chaves agrupadas, avisa quando o navegador ainda não permitiu notificações e mantém "Enviar um teste" sempre visível, desabilitado sem permissão.
- A aba Execução mostra modo, conexão e versão numa lista, e o comando de instalação ganhou o botão "Copiar".
- A conversa principal de um agente mostra cada execução como mensagem dele, com o resultado completo e o passo a passo abrindo no lugar.
- No menu lateral (e na busca dele), as etiquetas das conversas aparecem todas e com o nome inteiro, quebrando a linha quando não cabem, em vez de cortar o texto ou resumir em "+N".
- O menu lateral ganhou os filtros "rodando", "aguardando você" e "não lidas" acima dos projetos. Cada conversa mostra o tempo desde a última atividade e uma linha com o que está fazendo, inclusive dentro dos agrupadores. O item "Dashboard" passou a se chamar "Painel".
- O Início mostra, em três colunas, o que está com você (novidades dos agentes, decisões e conversas na sua vez), o que está em andamento e o que foi entregue hoje. O objetivo sugere os projetos mais recentes e envia com Ctrl+Enter (⌘+Enter no Mac). A lista de tarefas da organização saiu do Início e continua em "Ver tarefas".
- A Inbox ganhou a vista Novidades, com os avisos dos agentes agrupados por dia, filtro por agente, leitura no lugar e navegação por j/k. Com agentes cadastrados, a Inbox abre em Novidades; o número laranja ao lado dela no menu leva direto às conversas que aguardam você. A lista de conversas virou a vista Conversas, e o cartão de avisos do topo saiu.
- O Painel mostra o uso da semana e o plano, os números numa faixa, as conversas ativas em linhas com Permitir/Negar, as finalizadas hoje e os projetos com mais arquivos alterados. O gráfico de atividade e a lista de conversas recentes saíram.
- A tela Conversas ganhou chips de estado ("Em execução", "Sua vez", "Não lidas", "Finalizadas"), com os demais estados em "Mais filtros", e uma tabela com colunas de situação, projeto e atividade.
- Entregas virou uma linha do tempo única, com chips por projeto, "Copiar esta entrega" em cada uma e "Copiar o dia" respeitando o projeto escolhido. As colunas por projeto saíram.
- O projeto mostra o caminho ao lado do nome, abas com contagem ("N em aberto", "N com pendências"), filtros em chips e as conversas em "Em execução", "Sua vez" e "Recentes".
- As linhas de conversa das listas mostram o plano em segmentos, o selo de fechamento e o projeto com a branch em colunas. A bolinha azul de não lida saiu: na Inbox e em Conversas, a conversa não lida aparece com o título em destaque.
- A Organização mostra cada agente como um cartão, com novidades ou a próxima hora da rotina, o histórico das últimas execuções e o estado. As abas trazem a contagem.
- As Execuções da organização ficam agrupadas por dia, com filtro "Só problemas", aviso dos agentes desligados, resumo do período e duração com barra. Execuções bem mais lentas que o normal aparecem em laranja, perdidas no mesmo horário viram uma linha só, e cada linha abre com o relato inteiro.
- As Rotinas mostram a agenda em frase, a próxima hora (e por que não roda, quando for o caso), a última execução, a chave de ligar que salva na hora e a semana com os horários de cada dia.
- Tarefas ganhou uma barra para criar tarefa rápida, contadores dos estados abertos que também filtram e, na lista vazia, onde criar em cada projeto com organização.
- `/agentes` agora sempre abre a visão geral: os projetos com organização, cada um com os agentes, as últimas execuções, as novidades e a próxima rotina, e os projetos sem organização com "Criar". Não pula mais para o último projeto visto.
- O cabeçalho do agente reúne numa linha a chave de ligar, modelo e raciocínio, o chefe, "Rodar agora" e um menu com rodar com instrução, trocar chefe, duplicar e excluir. Com o agente desligado, um aviso diz o que deixa de rodar.
- A Memória do agente aparece como texto formatado, com "Editar" à parte e um medidor de uso que avisa perto do limite e acima dele.
- O Registro do agente ganhou chips por situação, busca, situação colorida, link curto para PR e issue, e a contagem na aba.
- A Definição do agente mostra ao lado do editor como o agente roda: cada campo do cabeçalho com o valor do arquivo ou o padrão, e a ajuda no próprio campo.
- No Git, a linha de cada repositório mostra a branch e a situação em texto ("4 para enviar", "em dia"), Pull e Push com a contagem só quando têm o que fazer, e um menu "⋯" com ver commits, mesclar, buscar no remoto, atualizar e copiar o caminho.
- O repositório aberto põe a caixa de commit ao lado dos arquivos, com campo de várias linhas (Ctrl+Enter commita), e lista em "Para enviar" os commits que o Push leva. Cada arquivo mostra o tipo por extenso ("modificado", "novo", "apagado").
- O Git mostra no topo os totais (commits para enviar, para baixar, sem upstream, alterações e erros) e, com três repositórios ou mais, separa os repositórios em "Com pendências" e "Sem pendências". O filtro virou o chip "Só com pendências", com a contagem do que aparece.
- A aba Git do projeto mostra quantos repositórios têm pendências, contando também os que estão atrás do remoto, com erro ou no meio de um merge.
- O bloco de trabalho da conversa agrupa as ações seguidas do mesmo tipo e da mesma pasta, diz quando uma falha foi refeita em seguida (sem abrir o bloco nem pintar o trilho de vermelho), mostra a faixa de erro com "Copiar", a duração do bloco e, fechado, chips com os arquivos editados e os subagentes.
- Cada turno começa com uma linha "Turno N" e os números dele (ações e arquivos alterados); a linha do que está rodando agora fica no trilho, com o comando logo abaixo. O compositor virou uma moldura única com os subagentes em cima e os controles numa barra embaixo, que cabe numa linha mesmo com os Detalhes abertos: Remote Control virou só o ícone, o modelo aparece sem o parêntese ("Default") e Permissões mostra só o modo. A dica "Enter envia · Ctrl+Enter quebra linha" saiu de baixo do compositor.
- No painel Detalhes, o plano vem primeiro, com a barra em segmentos, a tarefa atual e um menu "⋯" para trocar ou desligar; o Resumo vem logo abaixo e começa recolhido, com só a frase curta; aberto pelo título, mostra a linha do tempo, com os passos de cada fase recolhidos em "Ver os N passos". O app lembra se você deixou o Resumo aberto ou recolhido.

### Corrigido

- Uma conversa parada não volta mais a aparecer como não lida (ícone laranja no menu lateral, com o aviso "Enquanto você estava fora") 30 minutos depois do último turno. O fechamento do processo ocioso grava metadados no histórico, e isso era contado como atividade.
- Um comando em segundo plano que o Claude parou sozinho não aparece mais como "rodando" numa conversa já terminada. Depois que o app reiniciava, ele voltava como em execução e a conversa ficava marcada como trabalhando.

## [0.12.0] - 2026-11-12

As imagens devolvidas pelas ferramentas aparecem no chat, com visualizador, e a conversa ganha a aba Git. O Git do projeto foi reorganizado em abas, com busca, comparação entre branches e carregamento mais rápido.

### Adicionado

- Comparação entre branches na seção Commits: base escolhida por repositório, commits exclusivos de cada lado, arquivos e diffs desde o ancestral comum, sem trocar a branch de trabalho.
- A conversa ganhou a aba Git no painel lateral, ao lado do Terminal, com o mesmo painel do projeto. Numa conversa de worktree ela abre filtrada nessa worktree, com "Ver todos" para os demais repositórios; "Sem projeto" não tem a aba.
- Imagens devolvidas pelas ferramentas (como prints e PNGs lidos) aparecem no chat como miniaturas, visíveis mesmo com o bloco de ações recolhido, com um visualizador para passar entre elas.

### Alterado

- Git ganha busca por repositório ou branch, filtro de pendências e alternância entre Alterações e Commits, com acesso direto ao histórico de cada repositório. Worktrees mostram nomes curtos e o caminho completo continua disponível.
- Repositórios sem arquivos alterados deixam de mostrar o campo de commit; avisos de hooks aparecem junto da ação de commit. Rascunhos são preservados.
- Conversas do projeto separam título, resumo e metadados. A barra lateral recolhe os agentes, mantém seus contadores visíveis e reserva mais espaço às conversas abertas.
- Projetos ganha busca e atividade das conversas carregadas, com Renomear nas ações secundárias. O estado vazio de Tarefas oferece acesso à organização, e o Início distingue tarefas em andamento de conversas abertas.
- A página do projeto separa Conversas, Git e Organização em abas, abrindo Git por padrão. Conversas ficam numa lista única com busca, filtro por agrupador e estado; a gestão dos agrupadores é inline, e as ações do projeto ficam num menu. O Git carrega detalhes e histórico apenas ao abrir sua aba.
- O diff de um arquivo na lista de alterações abre em um modal amplo, com rolagem própria e fechamento por Escape, preservando a posição da lista e a distinção entre alterações preparadas e não preparadas.
- Repositórios Git usam fundos alternados, separadores e cabeçalhos destacados, com indicadores de alterações e sincronização em texto e ícones. Pull e Push têm botões com rótulos; a lista não exibe indicadores de sessão em execução.
- O único repositório abre automaticamente nas seções de alterações e commits. A escolha de expandir ou recolher fica salva por projeto, repositório e seção; reabrir um histórico já carregado só consulta o Git se houve mudança enquanto estava fechado.
- As listas Git mantêm linhas compactas no desktop, ações disponíveis por teclado e toque e espaço reservado para elas. Metadados e nomes longos são limitados para preservar a leitura em painéis estreitos.
- As seções de alterações e commits compartilham a leitura inicial do projeto. Preparar ou despreparar arquivos não recarrega mais o histórico; as atualizações ficam no repositório afetado e mudanças externas continuam sendo reconciliadas.
- O histórico mantém as páginas já abertas quando chegam novos commits e avisa quando há uma atualização para aplicar. As listas de commits para subir e baixar têm paginação própria e só são consultadas ao abrir; o painel de alterações deixa de buscar o histórico que não está sendo mostrado.

### Corrigido

- O resultado de uma ferramenta que devolve imagem deixa de mostrar o texto cru da imagem enquanto a conversa está ao vivo.
- Os seletores de branches usam campos de pesquisa sem autocomplete e com indicação para gerenciadores de senhas ignorarem o campo, evitando sugestões de credenciais ao trocar, mesclar ou consultar uma branch.
- O painel Git descobre worktrees vinculadas aos repositórios do projeto, inclusive em pastas ocultas ou externas, sem depender da sessão que as criou. Alterações e Commits usam a mesma lista; a identidade da worktree é preservada após preparar ou despreparar arquivos.
- Abrir a aba Git começa a carregar as alterações sem esperar outra consulta de resumo. Leituras simultâneas do resumo são compartilhadas, e respostas antigas não substituem eventos recentes. O servidor usa explicitamente `asyncio`, reduzindo a latência das consultas com muitos subprocessos Git no ambiente medido.
- Em telas estreitas, a página do projeto usa o menu recolhível já disponível nas demais telas, preservando espaço para alterações e commits. Sincronizar um repositório não recolhe mais sua lista quando ele fica em dia.
- Os diffs de arquivos preparados mostram só o conteúdo que entra no commit; os de alterações mostram o que mudou depois da preparação. Renomeações preparadas preservam a origem e o destino, sem aparecer como arquivos inteiramente novos.
- Ao trocar rapidamente de arquivo no histórico de commits, respostas atrasadas não substituem mais o diff selecionado nem mostram erros do arquivo anterior.
- Históricos com mais de mil commits locais não marcam mais commits ainda não enviados como enviados. Carregar novas páginas mantém a versão e os nomes das branches que estão sendo consultadas, mesmo depois de um checkout.

## [0.11.0] - 2026-11-11

Agora é possível trocar somente a autenticação de API sem separar conversas e dados. O Início mostra a configuração em uso e dá acesso à troca; modais preservam o conteúdo ao clicar fora e os controles indicam melhor as ações clicáveis.

### Adicionado

- O Início mostra a origem e a pasta de autenticação do Claude, avisa quando há troca pendente de reinício e oferece um atalho direto para alterar a configuração.

- Pasta do Claude em Preferências → Geral: escolha, por exemplo, `~/.claude-api` para trocar somente a autenticação de API após reiniciar. Conversas, projetos, agentes e preferências permanecem os mesmos; a autenticação original continua disponível pelo botão Usar pasta padrão.

### Corrigido

- Clicar fora de um modal não o fecha mais. Esc, X e ações explícitas continuam funcionando, preservando as proteções enquanto uma operação está em andamento.
- Botões e outros controles clicáveis habilitados mostram o cursor de clique.

## [0.10.0] - 2026-11-10

Chegam as conversas sem projeto: escolha "Sem projeto" em "Nova conversa" para abrir uma conversa numa pasta própria, sem cadastrar projeto. A conversa principal de um agente passa a mostrar o run em andamento, e a busca de sessões e a bolinha dos agentes na barra lateral foram corrigidas.

### Adicionado

- Conversas sem projeto: escolha "Sem projeto" em "Nova conversa" para abrir uma conversa numa pasta própria, criada pelo app, para tarefas na máquina e perguntas rápidas.
- A conversa principal de um agente mostra no topo o run em andamento, com link para a sessão dele, e fica laranja quando o run espera sua resposta.

### Corrigido

- A bolinha de um agente na barra lateral não fica mais girando depois que a execução termina.
- A busca de sessões não espreme mais os resultados quando eles passam da altura da lista: título, etiquetas e trecho aparecem inteiros e a lista rola.

## [0.9.0] - 2026-10-29

Chega a organização de agentes: por projeto, um agente no topo e subordinados, cada um um AGENT.md editado no app, com tarefas, rotinas, decisões e execuções num lugar só. Os agentes da 0.8.0 migram sozinhos, e o banco ganha uma cópia automática antes de cada migração.

### Adicionado

- Tela Projetos no menu lateral, com todos os projetos cadastrados, caminhos das pastas e edição do nome no Maestro sem renomear a pasta.
- **Organização de agentes.** A tela Agentes mostra, por projeto, a árvore de chefes e subordinados, com o estado de cada agente de relance. Cada agente é um `AGENT.md` que você edita no próprio app (um arquivo inválido mostra o erro na linha e mantém o que você digitou), com memória, registro, segredos, conversas e execuções à vista, e as ações de rodar agora, desligar, trocar o chefe, duplicar e apagar. As tarefas ficam num quadro, com responsável, revisor, comentários e decisões; um comentário acorda o outro lado, mas uma resposta a uma resposta não o acorda de volta, para chefe e subordinado não se acordarem em laço. Cada agente tem as suas rotinas, com horários, instrução e a opção de abrir uma tarefa a cada disparo, e cada disparo vira uma execução com o relato do que o agente fez. Os agentes trabalham com as ferramentas `maestro`: consultar e gravar o registro, avisar, listar, ler, criar, atualizar e comentar tarefas, decidir (perguntar a você), verificar o resultado de uma execução de CI do GitHub Actions e concluir. Um agente com `worktree: true` trabalha cada tarefa numa worktree própria, que o git do projeto ignora.
- Início e Inbox sobre a organização: o Início mostra o que precisa de você, o que está em andamento e as tarefas concluídas recentes, e a Inbox reúne as decisões e os avisos dos agentes. A conversa de um agente mostra a tarefa e as execuções dele.
- Comentários seus nos PRs voltam ao agente que abriu o PR, por consulta periódica ao GitHub ou por webhook assinado. O agente responde na conversa dele e não comenta no GitHub (configure o login e o segredo em Preferências → GitHub).
- Cópia automática do banco em `backups/` antes de cada migração de esquema, com as cinco mais recentes guardadas.

### Alterado

- Quem tinha agentes na 0.8.0: a página Agentes virou a organização. O `SKILL.md` de cada agente vira o corpo do `AGENT.md` e o `aprendizados.md` vira o `memoria.md`, na pasta `agents/<nome>/` da pasta de dados; as pastas antigas ficam em `specialists/<nome>.migrado`, sem apagar nada. Os horários viram uma rotina por agente. Os comandos que um agente antigo mandava pedir o seu ok passam a ser negados no `disallowedTools` e aparecem no relatório e num aviso na Inbox; edite o `AGENT.md` para liberá-los. A migração é automática na primeira subida e deixa um relatório em `agents/migracao-<data>.md`.
- O agente roda sem pedir ok para nada (`permissionMode: bypassPermissions`). A autonomia e a política de comandos da 0.8.0 saem; o que você quer proibir vai em `disallowedTools`, no `AGENT.md`, pelo nome da ferramenta (`mcp__servidor__ferramenta`, `WebFetch`) ou pelo servidor MCP inteiro (`mcp__servidor`).
- A variável `MAESTRO_SPECIALISTS_SCHEDULER` passou a se chamar `MAESTRO_ROUTINES_SCHEDULER`; o nome antigo continua valendo por esta versão.

### Removido

- A página Agentes antiga, a autonomia "pede ok para fora" e a política de comandos. O merge e o push deixam de pedir ok por conta do app; se precisar proibir algum, use `disallowedTools` no `AGENT.md`.

### Corrigido

- Abrir uma sessão depois de um travamento não cria mais uma cópia dela na lateral. A cópia temporária usada para medir o contexto fica fora da lista e seus arquivos são apagados ao fim da medição.
- A barra de uso da assinatura não some mais depois de reiniciar o app (mostra a última leitura, com o aviso no tooltip) e espera antes de consultar de novo quando a Anthropic limita as consultas.

## [0.8.0] - 2026-10-23

Chegam os Agentes, rotinas agendadas que o Maestro roda por você, e o painel de git na tela do projeto, com alterações, commits e merge. Também entram etiquetas nas conversas, agrupadores entre projetos, terminal da sessão, Remote Control, busca no texto das mensagens e o detalhamento do contexto.

### Adicionado

- Página **Agentes**: cadastre agentes, rotinas que o Maestro roda por você, cada uma com sua skill (`SKILL.md`), pasta e projetos, autonomia (pede ok antes de agir para fora, ou vai até o fim), horários, segredos (arquivo 600, só como variáveis de ambiente da sessão, nunca mostrados), memória (aprendizados e registro consultado por ferramenta) e histórico de execuções, e rode um deles na hora com "Rodar agora". A sessão do agente não pede ok para editar nem para rodar comandos locais; `git push`, `gh pr create`, `gh issue comment`, `gh issue close` e `gh release` pedem ok na autonomia que pede, e o merge, o push para a branch padrão e o push forçado pedem sempre. O agendador pula a execução se a anterior ainda roda ou espera você, ou se o uso da assinatura passa de 90%, registra uma execução "perdida" se o app estava desligado e alerta depois de duas execuções seguidas sem sucesso. Os avisos que os agentes deixam aparecem na Inbox, com um contador no item "Agentes" da barra, e as conversas de um agente levam o selo "Agente · nome". Os avisos também chegam como notificação do sistema, nas mesmas preferências das outras notificações (opção "Avisos dos agentes").
- Detalhamento do contexto da sessão (mensagens, ferramentas, MCP, skills, memória, agentes, buffer e espaço livre) num popover a partir do indicador, que agora fica sempre visível, e no painel de detalhes. Com a conversa fechada, mostra a última medição guardada, com a hora ("Medido às 14:32"). Se a conversa fechada nunca foi medida, o app abre uma cópia dela por alguns segundos, sem mandar mensagem, e mede na hora.
- Etiquetas nas conversas: cada etiqueta tem um slug e uma cor, vale para todos os projetos e aparece como badge em toda lista de conversas (menu lateral, Conversas, Caixa de entrada, Painel, Entregas, busca e cabeçalho). Aplique no painel de detalhes da conversa (Etiquetas → Editar, onde também dá para criar uma nova) e renomeie, troque a cor ou apague em Preferências → Etiquetas. A busca de conversas também acha pelo slug. No menu lateral e na busca de sessões, as etiquetas ficam numa linha abaixo do título e mostram até três, sem cortar o título.
- Painel de git na tela do projeto, no estilo do VS Code, para todos os repositórios do projeto de uma vez. Na seção **Alterações**: preparar e tirar da preparação por arquivo ou grupo, commitar (Ctrl+Enter), descartar com confirmação, ver o diff de cada arquivo, trocar e criar branch, mesclar outra branch, baixar (com merge), enviar, publicar uma branch nova e sincronizar. Um merge com conflito fica em andamento e mostra os arquivos em conflito, com as marcas nomeando a sua branch e a que entra, e o botão "Pedir ao Claude para resolver".
- Seção **Commits**, no estilo do GitLens e só para leitura: o histórico de cada repositório em páginas, com os grupos "Para subir" e "Para baixar", a escolha de outra branch sem trocar, e cada commit com seus arquivos, diff e os botões de copiar hash e mensagem.
- Agrupadores entre projetos: uma conversa pode ficar num agrupador criado em outro projeto, para juntar, por exemplo, o backend e o frontend do mesmo trabalho. O agrupador aparece na tela e na barra lateral de todo projeto que tem conversa nele (e sempre no projeto onde foi criado), com as conversas de todos; as de outro projeto levam o nome do projeto. Os seletores de agrupador (detalhes da conversa, nova conversa e filtro de Conversas) passam a oferecer os de qualquer projeto, com "Nome · Projeto" para os de fora. Remover o projeto onde o agrupador foi criado apaga o agrupador e solta as conversas dos outros projetos.
- O botão de remover agrupador também aparece na barra lateral (ao passar o mouse ou focar a linha) e no painel de detalhes da conversa, sempre com confirmação; nenhuma conversa é apagada.
- A busca de conversas (Ctrl K) também procura no texto das mensagens, mostra o trecho achado e abre a conversa na mensagem.
- Antes de trocar de branch, mesclar, baixar ou descartar num repositório onde uma sessão está em execução (aberta nele ou numa pasta acima, como a raiz do projeto), o app pede confirmação e diz qual sessão é.
- Com um turno em andamento, a conversa mostra no fim dele a lista de tarefas do Claude, atualizada no lugar, e uma linha viva com o que está acontecendo (pensando, escrevendo, a ação em execução ou "esperando você"), há quanto tempo e quantos tokens ele já gerou. Quando o turno termina, a lista fica apagada acima do "Concluído", só nos turnos que mexeram nela.
- Botão **Sugerir título** no cabeçalho da conversa: pede a um modelo três sugestões de título a partir do conteúdo (usa o modelo do agente de resumos, ou `haiku` se ele nunca foi configurado). Clicar numa sugestão renomeia a sessão, como a renomeação manual; "Gerar outras" pede novas e Esc ou um clique fora fecham sem mudar nada.
- **Remote Control** por sessão: um chip na barra do chat liga a sessão no app do Claude, no celular ou no claude.ai. As mensagens mandadas de lá aparecem no chat, e a sessão volta ligada sozinha depois de reiniciar.
- Terminal da sessão: aba Terminal no painel da conversa, play nos blocos de comando que roda o comando e manda a saída ao Claude, e anexo de trechos do terminal na mensagem. Precisa de bash 4.4 ou mais novo, ou de zsh; no macOS, onde o bash do sistema é antigo, usa o zsh.

### Alterado

- Ao iniciar uma conversa, a janela fecha na hora e a conversa abre em "Conectando", sem esperar o Claude subir.
- Trocar o **raciocínio** de uma sessão passa a valer na hora, sem reabrir a sessão.
- As chamadas de tarefa do Claude (TodoWrite, TaskCreate e TaskUpdate) deixam de aparecer como cartões no meio da conversa e já não contam como ações do turno: a lista do fim do turno é o registro.
- As ações da conversa aparecem numa linha clicável, sem caixa enquanto recolhidas: a descrição do que está rodando dá lugar ao resumo quando termina. Ações isoladas e raciocínio também começam recolhidos; falhas abrem os detalhes e a escolha manual de abrir ou fechar é preservada.
- No menu lateral, o agrupador sem nenhuma conversa ativa deixa de aparecer, e o projeto que só tinha agrupadores assim fica sem a seta de recolher. Ele continua na tela do projeto e nos seletores.
- O menu `/` abre na hora: a lista de comandos e skills de cada pasta fica guardada e é atualizada por trás a cada 10 minutos, ou logo que uma skill, comando ou plugin é instalado ou removido. Ela também passa a ser buscada assim que o campo de mensagem ganha foco, então só a primeira vez numa pasta nova espera o CLI.

### Segurança

- As ações de git do app nunca rodam hooks, editor, assinatura, drivers de merge ou filtros do repositório, e o envio usa o mesmo repositório temporário do fetch, sem ler a configuração do repositório e sem `--force`. Uma branch nunca é enviada para uma branch remota de outro nome. Repositório com Git LFS ou outro filtro fica só para leitura. Detalhes em `SECURITY.md`.
- O terminal da sessão é um shell interativo com os seus privilégios, aberto só na pasta da sessão, por WebSocket com `Origin` do app. Nenhuma rota, ferramenta ou mensagem do app o aciona além do play, que exige o seu clique. Detalhes em `SECURITY.md`.

### Corrigido

- Uma conversa parada com um Monitor ou comandos em segundo plano rodando não é mais fechada por inatividade, inclusive depois de reiniciar o app.
- No painel Detalhes, a linha Branch passa a vir recolhida quando o projeto tem vários repositórios: mostra o primeiro e um botão para expandir os demais e voltar a recolher.

## [0.7.0] - 2026-10-12

Temas Dracula e Monokai para a interface, limite de CPU das sessões e o modelo de cada subagente à vista na conversa.

### Adicionado

- Temas da interface: em Preferências → Geral o usuário escolhe entre Maestro (o atual), Dracula e os seis filtros do Monokai Pro (Pro, Machine, Octagon, Ristretto, Spectrum e Classic). A troca vale na hora, só neste navegador. Nos temas novos os blocos de código ganham o realce colorido do tema; o Maestro continua sóbrio. Uma prévia de uma sessão aberta, logo abaixo, mostra o tema do cartão sob o mouse ou em foco antes de você escolher.
- Limite de CPU das sessões: o serviço systemd ganha `CPUWeight` e `CPUQuota` (60% dos núcleos), e cada processo do Claude roda com `nice` 10. Um teste pesado ou um loop de subagentes não trava mais a máquina. Ajuste com `MAESTRO_CPU_WEIGHT`, `MAESTRO_CPU_QUOTA` e `MAESTRO_SESSION_NICE`. Quem já tem o serviço instalado precisa rodar `service install` de novo; o `nice` só vale depois de reiniciar o agentd.
- Cada subagente mostra o modelo que está usando (por exemplo, "Sonnet 5.5"), ao lado do tipo, no cartão e na faixa de subagentes em execução. No histórico, o modelo aparece quando a conversa guardou o transcrito do subagente.
- Escritas de arquivo feitas por subagentes (Edit, Write e MultiEdit) aparecem na conversa como ações novas, com o nome do subagente, na ordem em que acontecem. Elas continuam também no cartão do subagente e entram uma vez só na contagem do fim do turno.

## [0.6.0] - 2026-10-08

Claude do sistema com atualização pelo próprio app, aviso de versão nova do Claude no menu lateral e a marcação Descartar para tirar conversas das listas.

### Adicionado

- O app usa o Claude instalado no sistema quando ele é mais novo que o embutido, então modelos novos aparecem sem esperar uma versão do Maestro, e a lista de modelos se renova sozinha quando o Claude em uso muda. `MAESTRO_CLAUDE_CLI=bundled` volta para o embutido.
- "Atualizar o Claude" no menu de modelos: roda `claude update` e renova a lista de modelos na hora.
- Aviso no menu lateral quando sai uma versão nova do Claude, com atualização num clique. `MAESTRO_CLAUDE_CHECK=0` desliga a consulta.
- Marcação "Descartar" no menu de status da conversa e botão "Descartar" ao lado de "Finalizar" na lista de Conversas e no cabeçalho da conversa: a conversa sai do menu lateral, de Concluídas e do Painel, e fica na nova aba Descartadas, de onde volta com "Remover marcação". Descartar não para uma execução em andamento.

## [0.5.0] - 2026-10-07

Serviço oficial para rodar o Maestro no Linux e no macOS, e atualização pelo próprio app com um clique. Também chegam a tela de Entregas, a leitura de arquivos markdown e o rascunho por conversa.

### Adicionado

- Comando `claudio-maestro service install` (e `uninstall`, `status`) para rodar o app como serviço no Linux (systemd) e no macOS (launchd), com as sessões sobrevivendo ao reinício. Ele recusa quando já existe outro serviço que roda o Maestro, e o comando de instalação mostrado no app leva a `--port` quando o app não roda na porta padrão.
- Botão **Atualizar agora** no aviso de versão nova: atualiza o clone, instala as dependências, compila e reinicia o app sozinho, desfazendo tudo se algum passo falhar e marcando o passo que quebrou. Com sessões abertas que cairiam no reinício, pede confirmação antes. O app avisa quando roda num terminal ou num serviço próprio, e Preferências ganhou a aba Execução.
- Depois de atualizar pelo botão, o rodapé do menu mostra "Atualizado para X" e, quando a versão nova muda o agentd, um aviso com **Reiniciar agentd**, que só fica ativo sem sessões abertas nele.
- Tela "Entregas": o que foi finalizado em cada dia, em todos os projetos, num quadro com uma raia por projeto (título e tópicos escritos pelo agente de resumos), a régua do dia, as conversas em andamento e a cópia do dia ou de um projeto em markdown para a daily.
- Caminhos de arquivos `.md` na conversa, nas ferramentas e no plano viram links que abrem o documento renderizado numa aba nova, só para leitura. A página acompanha as edições ao voltar para a aba e tem "Abrir no editor".
- O texto digitado e as imagens anexadas na caixa de mensagem ficam salvos por conversa, mesmo ao trocar de sessão. O texto também sobrevive a recarregar a página; as imagens, não.
- O modo "Sem perguntas" pode ser o padrão das conversas novas (Preferências) e ser escolhido na janela de nova conversa, sempre com confirmação ao escolher. O `defaultMode: bypassPermissions` do `settings.json` do CLI continua ignorado.

### Alterado

- A caixa de mensagem ficou um pouco mais alta (15%).

### Corrigido

- A tela inteira podia rolar além do rodapé e deixar uma faixa vazia embaixo, cortando o topo do menu lateral, quando a lista do menu era maior que a janela.
- Em janelas estreitas ou baixas, a página da conversa não ganha mais barras de rolagem próprias: os botões do cabeçalho quebram linha em vez de vazar, e só a conversa rola.

## [0.4.0] - 2026-10-05

O menu lateral passa a mostrar o plano da assinatura e quanto já foi usado da sessão e da semana, com o horário em que cada limite renova, sem precisar abrir o CLI.

### Adicionado

- O rodapé do menu lateral mostra o plano e o consumo da assinatura, como o `/usage` do CLI: o plano (por exemplo, Max 20x), a sessão (5 horas) e a semana, com o percentual usado e o horário em que cada limite renova. A cor muda quando o limite se aproxima, e o consumo por modelo aparece ao passar o mouse sobre a linha Semana. `MAESTRO_USAGE_CHECK=0` desliga a consulta.

## [0.3.0] - 2026-10-05

O app passa a avisar quando a branch de um projeto tem commits novos no remoto para baixar, e trocar uma conversa em andamento para o modo sem perguntas passa a funcionar.

### Adicionado

- O app confere de tempos em tempos (a cada 5 minutos, com o app aberto) se a branch atual tem commits novos no remoto. Uma seta laranja ao lado da branch no menu lateral, uma etiqueta "↓ 3 para baixar" no cabeçalho da conversa e a linha Branch do painel Detalhes avisam o que falta baixar, com "Verificar agora" para conferir na hora. O app só avisa: o pull continua com você.

### Corrigido

- Trocar uma conversa em andamento para o modo sem perguntas não falha mais com "Cannot set permission mode to bypassPermissions".

## [0.2.0] - 2026-10-05

Versão de uso diário: sessões que sobrevivem ao reinício do backend, marcações de sessão, verificação de fechamento, notificações e uma conversa redesenhada, mais compacta e com cara de mensageiro. A partir dela, o app avisa no menu lateral quando sai uma versão nova.

### Adicionado

- O rodapé do menu lateral mostra a versão instalada e avisa quando sai uma versão nova, com as notas e os comandos para atualizar. `MAESTRO_UPDATE_CHECK=0` desliga a consulta ao GitHub.
- Ao voltar para uma conversa depois de um tempo, um resumo mostra o que aconteceu e o que falta.
- Notificações do sistema quando uma conversa precisa de você (Preferências → Notificações).
- Cada subagente na faixa acima do campo de mensagem mostra há quanto tempo está rodando (ou quanto durou), e avisa quando passa mais de 10 minutos sem atividade.
- Na Inbox, j/k movem, Enter abre, a permite e d nega, sem abrir cada conversa.
- Ao pedir mudanças num plano, dá para comentar passos específicos.
- O pedido de permissão para editar mostra o diff, e "Permitir sempre" diz a regra que vai ser gravada e onde ela vale.
- Marcações de sessão: Em espera (com data para voltar sozinha), Bloqueada (com nota), Para revisar e Prioridade. Pelo botão "Marcar" no cabeçalho ou pelo clique direito numa conversa. A barra lateral ganha as faixas "Para revisar" e "Depois", a Inbox ganha as abas de mesmo nome e o painel um card "Para revisar". Sessões marcadas não finalizam por inatividade, e enviar uma mensagem tira a marcação.
- Tamanho do texto ajustável nas Preferências (de 90% a 150%), guardado no navegador. Todos os tamanhos de fonte crescem juntos.
- `MAESTRO_PREVIEW_PORT`: porta opcional para ver o frontend de uma worktree ao lado do app, usando o mesmo backend.
- Comandos que o Claude roda em background mostram no cartão se continuam rodando, concluíram, falharam ou foram parados, e aparecem na faixa acima da caixa de mensagem, com o botão para pará-los. Enquanto rodam, a sessão aparece como rodando na barra lateral e não é fechada por inatividade. Se o turno termina com comando ou subagente ainda rodando em background, o fim da conversa mostra "Aguardando…" em âmbar.
- A largura do menu lateral pode ser ajustada arrastando a borda direita dele (ou com as setas do teclado), e fica guardada no navegador. Duplo clique volta ao padrão.
- No menu lateral, as conversas em "Sua vez" mostram há quanto tempo foi a última interação ("3 min", "1 h", "2 dias").
- Sessões continuam rodando quando o backend reinicia, inclusive perguntas pendentes e subagentes. Uma sessão que não sobreviveu aparece como Interrompida, com o motivo quando o agente deixou uma mensagem. `MAESTRO_AGENTD=0` desliga isso.
- O agente de resumos confere se a conversa pode ser fechada: alguns minutos depois de o turno terminar, a sessão mostra "Pode fechar", "Falta ação sua" ou "Entrega incompleta", com a lista do que falta, o botão "Já fiz" e, quando pode fechar, "Finalizar conversa". A aba "Pode fechar" na Inbox junta essas conversas, e a verificação automática pode ser desligada nas Preferências.

### Alterado

- A conversa ficou mais fluida: o texto chega num ritmo constante, itens novos entram suavemente, um pedido de decisão brilha uma vez ao chegar e linhas abrem sem pular. Com movimento reduzido no sistema, tudo é instantâneo.
- O trilho da conversa mostra o tipo de cada item: um ponto para o texto, uma lâmpada para o raciocínio e o ícone da ação em cada bloco de trabalho. Rodando, esperando você (triângulo) e erro (círculo com ×) têm forma própria. No chat, âmbar indica o que está rodando ou esperando, e verde o que foi concluído.
- O chat ficou mais largo e mais compacto: o que o Claude faz entre duas respostas aparece num bloco só; cada ação vira uma linha, comandos que deram certo ficam em uma linha e entrada e saída abrem com um clique. O bloco abre sozinho quando algo falha, e o rodapé de cada turno virou uma linha discreta.
- Todas as ações do Claude (comando, leitura, busca, edição, ferramenta e subagente) têm o mesmo cabeçalho, com um tom discreto por tipo (azul-aço para comando, verde-água para arquivos, lilás para subagente) e o estado à direita. As ações de um subagente começam recolhidas.
- Nos Detalhes, o plano aparece de forma compacta: as tarefas concluídas ficam recolhidas, a atual vem em destaque com as duas próximas, e "Trocar plano…" e "Desligar" foram para o rodapé da seção Plano.
- O raciocínio aparece numa linha, com a lâmpada, o tempo e uma prévia do texto; um clique abre o texto completo. Pensamentos seguidos viram um só, e os vazios somem.
- Visual mais arredondado: a fonte da interface agora é a Rubik, e botões, cards, campos e menus ganharam cantos mais redondos (blocos de código continuam com 8px). Etiquetas pequenas viraram pílulas.
- A conversa ficou com cara de mensageiro: o que você manda aparece em balão verde suave à direita. As respostas do Claude aparecem como texto corrido, sem balão; só o trabalho fica em caixas.
- O menu lateral ficou mais compacto: ícones na navegação, cada projeto numa linha com a branch ao lado, um círculo quando há conversa rodando e as conversas abertas logo abaixo dele, e sem a lista à parte de conversas abertas: elas ficam sob o projeto (primeiro o que espera você), e os projetos sem conversa aberta ficam recolhidos em "Outros projetos".

### Corrigido

- O cartão de um subagente em execução mostrava como título a última ação dele ("Running cd …"); agora mantém a descrição dada no lançamento, e a ação atual aparece abaixo.
- Logo depois da meia-noite, algo de menos de uma hora atrás aparecia como "ontem"; agora mostra "há N min".
- As sessões abertas pelo Maestro passam a aparecer na lista de sessões da extensão do Claude no VSCode e no Cursor. As anteriores continuam fora dela.
- Com um plano longo no painel Detalhes, a página inteira deixava de caber na janela e ganhava uma barra de rolagem extra, com espaço vazio embaixo (aparecia em telas de 1080p).
- Uma conversa continuada por outro processo (o Claude no terminal ou outra janela do app) passa a aparecer na tela, e a próxima mensagem segue dela em vez de criar um ramo na conversa.
- Subagentes que já tinham terminado, ou que morreram sem avisar, continuavam aparecendo como "Rodando" (e a sessão como ocupada), inclusive depois de reiniciar o backend, e "Parar subagentes" tentava parar algo que não existia. Agora o estado final vem da notificação gravada na conversa, e um subagente sem nenhuma atividade por mais de 3 horas passa a "Parado"; se der sinal de vida depois, volta a refletir o estado real. A contagem vale desde a última atividade, então um subagente que trabalha há horas não é dado como perdido. Os que continuam rodando em segundo plano podem ser parados pelo botão "Parar subagentes", e os que já tinham respondido de forma síncrona saem de "rodando" na hora.

## [0.1.0] - 2026-10-01

Primeira versão pública.

### Adicionado

- Sessões do Claude de vários projetos numa tela só, com estados de relance: rodando, esperando você e finalizada.
- Conversa com streaming e blocos próprios: markdown, raciocínio, leitura, edição com diff, comando com saída, busca, subagentes e planos.
- Permissões, perguntas e aprovação de planos pela interface.
- Branch git de cada repositório do projeto, inclusive worktrees, e alterações de cada conversa.
- Retomada de conversas do CLI e da extensão, busca e ocultação.
- Controles por conversa: modelo, raciocínio, modo de permissão, imagens, comandos `/` e menções `@`.
- Grupos de conversas, progresso de planos e resumo das conversas por um agente do app.
- Comando único `uv run claudio-maestro`, que compila o frontend quando preciso e serve tudo numa porta.
- Portas configuráveis por `MAESTRO_PORT` e `MAESTRO_DEV_PORT`.
- Seletor de pastas nativo no macOS.
