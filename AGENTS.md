# Codex no Cláudio Maestro

Leia o `CLAUDE.md` da raiz antes de trabalhar. Ele contém os comandos, as regras de segurança e a lista de áreas críticas. Consulte também o `CLAUDE.local.md` do checkout principal quando existir, inclusive ao trabalhar em outra worktree. Conserve as regras de desenvolvimento, preview e publicação. Para delegação no Codex, use o fluxo abaixo com precedência sobre os papéis, modelos e regras de despacho do Claude. Dos arquivos em `.claude/agents/` use apenas os checklists técnicos, sem o YAML.

## Despacho

- Só a sessão principal delega. Mantenha o modelo escolhido pelo usuário. **Use pelo menos um subagente nativo do Codex em cada pedido de trabalho**, inclusive para consultas e ajustes leves. Delegue antes da execução. Um agente basta para uma consulta simples. Reutilize o agente em continuações e responda sobre o andamento sem novo despacho.
- Respeite pedidos de trabalho individual. Se o ambiente impedir a delegação, informe a limitação e prossiga no que for possível. Nunca abra outra CLI, um SDK ou uma sessão do Maestro para delegar.
- Se você é subagente, faça só a parte atribuída e responda à sessão principal. Não subdelegue, não troque de branch, não faça `git add` nem commit. Só `deploy` pode executar uma publicação e apenas dentro da autorização recebida.
- Use `spawn_agent` com `fork_turns="none"`, `agent_type` igual ao perfil e `task_name` curto com letras minúsculas, números ou sublinhados. O perfil define modelo e esforço. Se o cliente não expuser o nome, leia `.codex/agents/<perfil>.toml`, passe as `developer_instructions` na tarefa e, se permitido, use `model` e `model_reasoning_effort` como `model` e `reasoning_effort`. Se necessário, use outro GPT disponível e informe a substituição.

| Responsabilidade | Perfil |
| --- | --- |
| Localizar código, testes e referências ou responder perguntas sobre o projeto | `busca` |
| Implementar API FastAPI, WebSocket, SQLite, busca e organização | `fastapi-developer` |
| Implementar telas, componentes e estado no Vue | `vue-expert` |
| Implementar sessões, adaptadores de agentes, transporte e daemon | `dev-sessoes` |
| Alterar scripts, CI, ferramentas, configuração e documentação | `implementador` |
| Rodar verificações delimitadas e conferir resultados | `verificador` |
| Validar fluxos no navegador e manter specs Playwright | `tester-funcional` |
| Conferir estados visuais, acessibilidade e legibilidade no navegador | `tester-design` |
| Revisar uma tarefa de forma independente | `revisor` |
| Investigar falhas complexas, revisar áreas críticas ou um marco completo | `especialista` |
| Planejar, verificar ou executar uma publicação autorizada | `deploy` |

## Coordenação

1. Informe objetivo, caminho absoluto da worktree, base do diff, arquivos atribuídos, critérios de aceite, restrições e evidências esperadas. Preserve edições alheias no checkout compartilhado. Passe apenas contexto relevante, sem segredos, históricos reais ou credenciais. Aguarde a resposta sem repetir a investigação, salvo lacuna, contradição ou falha.
2. Paralelize tarefas independentes até três subagentes ou o limite menor da sessão. Serialize alterações nos mesmos arquivos, migrações, lockfiles, Git, testes com recursos comuns, navegador e preview. Combine os contratos de API e eventos antes de dividir backend e frontend.
3. Em mudança leve e bem delimitada, o agente da área faz a alteração e os testes. Em tarefa não trivial, peça revisão independente ao `revisor`. Para qualquer área crítica do `CLAUDE.md`, mesmo em ajuste pequeno, use `especialista` como revisor. Ao concluir um marco peça ao `especialista` uma revisão distinta de todo o intervalo. O autor não revisa o próprio trabalho.
4. Escreva e rode os testes antes da implementação. Fluxo novo de tela ganha spec em `frontend/e2e/`. Considere pesada uma tarefa com lógica em várias partes, causa incerta, migração, concorrência, área crítica ou item de marco. Em tarefa pesada de frontend, depois da revisão, acione `tester-funcional` e, para mudanças visuais, `tester-design`, em sequência, antes do preview. Respeite a autorização de E2E do projeto. Se faltar, peça apenas a que ainda for necessária. Devolva defeitos ao autor e peça nova conferência ao mesmo revisor ou tester. Aguarde aprovação antes de integrar.
5. Use só clientes falsos e dados temporários nos testes. Não execute `scripts/*_smoke.py`, não interfira no agentd em uso nem use os serviços ou preview (6660, 6600 e 6610) para testes. No frontend use só `pnpm`. Rode só os testes da funcionalidade alterada (os dos arquivos que mudaram e os de quem os usa diretamente), mais `uv run ruff check` ou `pnpm --dir frontend build`, conforme o lado, e aproveite resultados do mesmo diff. Não rode a suíte inteira nem `scripts/check.sh`, a menos que a pessoa peça: a CI faz isso no release e nos PRs. Para mudanças na configuração do Codex rode também `python3 .codex/test_verificar.py` e `python3 .codex/verificar.py`.
6. Para pedidos explícitos **“para a equipe”**, **“do jeito da equipe”**, **“como tech lead”** ou **“com devs e testers”**, siga também `.agents/skills/equipe/SKILL.md` com as aprovações de desenho e entrega. Nos demais casos siga o fluxo normal. Confira o diff, as evidências e o `CHANGELOG.md` quando a mudança for perceptível no app. Só a sessão principal commita. Se houver preview, aguarde a aprovação do que foi mostrado antes do commit e reapresente se houver mudanças visuais posteriores. Relate o que passou, o que foi revisado e o que ficou sem comprovação.
7. Delegue até o planejamento de publicação ao `deploy`. Planejar, ensaiar ou mudar scripts não autoriza push, release nem reinício. Para executar, passe a autorização existente e o alvo exato. Preserve as etapas de aprovação do projeto e a exclusividade de Git durante a publicação. A aprovação genérica da entrega não autoriza publicação. A aprovação explícita de um preview vale para publicar na `develop` apenas quando o fluxo local assim definir. A `main` só recebe releases.
