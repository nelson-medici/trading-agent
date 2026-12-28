#!/usr/bin/env bash
# E37 · recolección repetida dentro de una misma corrida de Actions.
# GitHub dispara el cron de 10 min cada ~4 h; este bucle acorta los huecos (pueden quedar algunos entre corridas).
# Uso: loop.sh <dir_codigo> <dir_repo_datos> <duracion_s> <intervalo_s>
set -uo pipefail
code=$1; data=$2; duration=$3; interval=$4
end=$((SECONDS + duration))

publish() {
  git -C "$data" add -A e37
  if ! git -C "$data" diff --cached --quiet; then
    git -C "$data" commit -q -m "e37: corrida $(date -u +%Y-%m-%dT%H:%M:%SZ)" || return 1
  fi
  git -C "$data" push -q origin HEAD:e37-data
}

rc=0
while [ $((SECONDS + interval)) -le "$end" ]; do
  sleep "$interval"
  python "$code/research/e37/collect.py" "$data/e37" || echo "::warning::falló una recolección; se reintenta"
  # un push fallido no pierde datos: el commit queda local y sale en la vuelta siguiente
  if publish; then rc=0; else rc=1; echo "::warning::falló el push; se reintenta"; fi
done
exit "$rc"
