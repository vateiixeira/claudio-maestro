---
name: equipe
description: Coordena uma funcionalidade, correção ou análise do Cláudio Maestro quando o usuário pedir “para a equipe”, “do jeito da equipe”, “como tech lead” ou “com devs e testers”. Use o fluxo comum do AGENTS.md para os demais pedidos.
---

# Equipe do Cláudio Maestro

Na sessão principal, coordene os perfis do `AGENTS.md` da raiz. Os agentes implementam e apresentam evidências. Você decide com base nos resultados, cuida dos commits e conduz as duas aprovações. Se for subagente, execute só sua atribuição.

## Desenho

Peça a `busca` o fluxo atual com arquivos e linhas. Para bug, estabeleça a causa e o caso de regressão. Em análise sem alteração, entregue as conclusões com referências e incertezas e encerre sem desenvolvimento ou aprovações.

Para mudança, registre um desenho curto em `docs/superpowers/specs/AAAA-MM-DD-<nome>-design.md` da worktree (local, ignorado pelo Git). Para correção pontual bastam causa, solução e teste. Inclua o que se aplica ao pedido.

- Descreva a interação e os estados de cada tela afetada, inclusive carregamento, vazio, erro, conteúdo longo, foco, falta de conexão e recuperação.
- Defina o contrato HTTP ou WebSocket, persistência e compatibilidade com as sessões existentes. Identifique áreas críticas do `CLAUDE.md`.
- Divida por perfil, arquivos, dependências, grupos paralelos e critérios de aceite. Reserve um único responsável por recurso compartilhado.

**Primeira aprovação.** Mostre o desenho resumido ao usuário e aguarde a aprovação antes de implementar. Se ele pedir ajustes, revise o desenho. Aproveite aprovação já dada para o mesmo desenho.

## Execução e revisão

Passe o desenho aprovado à equipe com o caminho da worktree e o commit base. Distribua só as partes necessárias entre `fastapi-developer`, `dev-sessoes`, `vue-expert` e `implementador`. Comece pelo teste que falha e combine o contrato antes das implementações que dependem dele.

Peça revisão por tarefa e por marco conforme o `AGENTS.md`. Depois da revisão, valide os fluxos afetados com `tester-funcional` e em seguida as telas com `tester-design`, em ambiente isolado. Não abra preview com reprovação pendente. Devolva falhas ao responsável e repita as verificações afetadas. Se o mesmo bloqueio persistir por duas rodadas, apresente a evidência e a decisão necessária ao usuário.

## Entrega

**Segunda aprovação.** Apresente ao usuário o resultado para aceite, com escopo entregue e pendente, vereditos, correções, comandos, contagens reais, capturas conferidas e commits já feitos. Quando houver preview, aguarde a aprovação visual antes de commitar. Identifique o que depende de decisão. Para publicação, siga as regras de autorização do `AGENTS.md` da raiz.
