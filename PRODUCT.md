# Product

## Register

product

## Users

Um desenvolvedor por instalação, que usa o app o dia inteiro na própria máquina (Linux ou macOS), num monitor de mesa, geralmente com várias sessões do agente de código rodando ao mesmo tempo em projetos diferentes. Ele acompanha várias sessões ao mesmo tempo e entra nos detalhes (conversas, diffs, saídas de comando) quando precisa.

## Product Purpose

App web local que substitui a extensão do VSCode e o CLI do Claude Code no uso diário. Controla sessões pelo Claude Agent SDK em Python e abre no navegador.

Resolve dois problemas: a extensão do VSCode é pesada e ruim para trabalhar em vários projetos ao mesmo tempo, e o terminal dificulta ler diffs, saídas e estados. Sucesso é o usuário saber, de relance, o que precisa dele, o que está rodando e o que foi entregue.

## Brand Personality

Leve, claro, calmo. Ferramenta que some na tarefa: neutra, com pouca cor e cada cor com um significado. Dá confiança pela legibilidade, não por enfeite. Textos da interface em português brasileiro, diretos.

## Anti-references

- Cara de IDE: árvore de arquivos, abas de editor, painéis acoplados, barra de status cheia. O app não deve virar um IDE.
- A extensão do VSCode: pesada, presa a um projeto por vez.
- O terminal: tudo no mesmo cinza, estados e diffs difíceis de separar.
- Gradientes chamativos, glassmorphism, neon sobre preto, cara de produto de IA genérico.
- Cor usada como decoração: verde ou laranja em todo lugar até deixar de significar algo.
- A marca "Claude Code" na interface.
- Texto todo em maiúsculas, rótulo miúdo acima do título, pontos no meio (·) para juntar dados e nomes técnicos no lugar dos que a pessoa usa.

## Design Principles

- **Organização antes de sessões.** Início reúne o que espera por você, o trabalho em andamento e o que foi entregue. A conversa fica a um clique, mas não é o ponto de partida.
- **Leitura antes de tudo.** Diffs, saídas, tabelas e respostas longas precisam ser fáceis de ler; o resto serve a isso.
- **Cor é sinal.** Marfim (`primary`) para agir, selecionar e focar; âmbar (`secondary`) só para o que espera a pessoa; verde (`ok`) para rodando e deu certo; azul (`info`) para novidades e links; vermelho para erro. Um alerta que não pede a pessoa (modo "Sem perguntas", contexto cheio) usa `warning-soft`. Todo o resto é neutro.
- **Categoria tem cara própria.** Projetos, bots, agentes e tipos de trabalho têm emoji e cor definidos num lugar só (`identity.ts` e `projectIdentity.ts`) e desenhados por `KindMark` e `ProjectMark`. O nome vem sempre escrito ao lado, e a marca não se repete em toda linha de uma lista de iguais.
- **Estado de relance.** Cada estado tem forma própria além da cor: pêndulo rodando, fermata esperando a pessoa, pausa quando só já respondeu, visto finalizada. A fermata é o único sinal que chama, e vale igual na Caixa, no Início, na coluna e na conversa.
- **Leve, não IDE.** Na dúvida entre duas soluções, a que mantém o app leve e a leitura clara.
- **Camadas, não caixas.** Seções se separam por espaço e uma linha fina. Cartão só para um objeto que se abre ou se responde, e nunca um cartão dentro de outro.
- **A conversa é um chat, com a partitura à mão.** O que a pessoa manda fica à direita, num balão próprio (`own`), o único preenchido da conversa; o que espera na fila é só contorno. A resposta fica à esquerda, em texto aberto sob o rosto e o nome de quem responde: texto longo, código e tabela não cabem em balão. A pauta é uma linha no cabeçalho da resposta e abre, em horário real, ao toque. Pedidos anteriores e respostas longas ficam dobrados. Quem trabalha, no quê e há quanto tempo fica junto do campo, com o Parar.
- **Desfazer antes de perguntar.** O que tem volta acontece na hora e oferece "Desfazer". Confirmação fica para o que apaga de vez. A barra de salvar só aparece quando algo mudou.
- **O endereço guarda a tela.** Busca, aba e filtros ficam na URL (`useUrlFilter`).
- **Movimento mostra mudança.** Anima só o que mudou por ação da pessoa ou do agente. O que já estava na tela não se anima ao abrir.

## Visual

Títulos e textos em Instrument Sans (88% de largura nos títulos), JetBrains Mono só para código, caminho e branch. Os tokens ficam em `frontend/src/style.css` (`@theme`) e os outros temas em `frontend/src/themes.css`. Peças comuns em `frontend/src/components/ui/`: quatro botões (`buttonStyles.ts`), `TextField`, `ChoiceList`, `ToggleSwitch`, `TextParts` (texto longo por trechos), `SaveBar`, `FigureStrip`, `BarRows`, `GroupHeader` e `PageFrame`.

## Accessibility & Inclusion

- WCAG AA: texto com contraste mínimo de 4,5:1, indicador de foco com 3:1.
- Foco de teclado sempre visível; navegação por teclado nos menus e no campo de mensagem.
- Alvos de toque com 44 px. Abaixo de 1024 px as telas principais ficam numa barra inferior; no celular, os diálogos sobem de baixo.
- Estados nunca dependem só da cor (forma do ícone e texto acompanham).
- Respeita `prefers-reduced-motion`.
- Leitores de tela ouvem respostas concluídas, não cada caractere transmitido.
