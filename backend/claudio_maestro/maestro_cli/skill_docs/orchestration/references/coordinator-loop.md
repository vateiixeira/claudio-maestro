# Laço do coordenador

## DAGs de Tasks

Uma Task precisa de um Run, então crie um primeiro. Workers que editam os mesmos arquivos
ao mesmo tempo precisam de worktrees separadas.

```text
maestro orchestration run-create --objective "<objetivo>"
maestro orchestration task-create --spec "<trabalho dependente>" --deps <json_array>
maestro orchestration task-list --ready --brief
maestro orchestration worker-start --task <task_id> --worktree current --agent <agente>
```

A cada despertar, inicie as Tasks que o `task-list --ready` mostrar.

## Vários Runs

Um `run-create` posterior mantém os seus Runs anteriores: o correio deles ainda acorda você, mas
os comandos sem `--run` usam o Run mais novo, então passe `--run <id>` para um anterior.
O `run-use` mantém só o Run que ele nomeia.
