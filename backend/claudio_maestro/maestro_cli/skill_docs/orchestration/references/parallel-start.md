# Inicie workers independentes em paralelo

Cada `worker-start` espera até o agente dele ficar pronto (muitas vezes cerca de 10 segundos). Muitos agentes rodam
as próprias chamadas de ferramenta uma depois da outra, então chamadas de ferramenta separadas não se sobrepõem. Inicie um grupo de até
cerca de 4 com um único comando de shell, e depois inicie o resto conforme esse grupo voltar.

Regras:

- Ponha cada spec no próprio arquivo e passe `--spec-file`, para que nenhum argumento precise de aspas.
- Dê a cada início o próprio arquivo de recibo e o próprio arquivo de erro, e colete o status de saída de cada um.
- Leia todo recibo, inclusive depois de uma falha: um recibo com `next`, `failedStage` ou passos de recuperação
  é tratado exatamente como o de um início único. Um recibo ausente ou cortado é um resultado
  desconhecido: confira `maestro orchestration worker-list` antes de qualquer outra coisa, e
  nunca inicie essa spec de novo às cegas.

Shells POSIX (bash, zsh):

```sh
d=$(mktemp -d)
maestro orchestration worker-start --spec-file w1.md --worktree new-child --name w1 --agent <agente> >"$d/w1.out" 2>"$d/w1.err" & p1=$!
maestro orchestration worker-start --spec-file w2.md --worktree new-child --name w2 --agent <agente> >"$d/w2.out" 2>"$d/w2.err" & p2=$!
s=0; wait "$p1" || s=$?; echo "w1 exit $s"
s=0; wait "$p2" || s=$?; echo "w2 exit $s"
for f in "$d"/*; do echo "== $f"; cat "$f"; done
```
