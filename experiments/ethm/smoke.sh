#!/usr/bin/env bash
# Prove that ethm answers inside the selected tasks' own containers before any agent is paid for.
# Usage: smoke.sh BINARY TASK...
set -euo pipefail
binary=$1; shift
make() { uv run python experiments/experiment.py ethm make --arm B1 --task "$1" --binary "$binary"; }
fork_done=
for task in "$@"; do
  if [ -f "tasks/$task/environment/docker-compose.yaml" ]; then
    [ -z "$fork_done" ] || continue
    fork_done=1
    folder=$(make "$task")
    compose=(docker compose -p smoke -f "$folder/environment/docker-compose.yaml")
    trap '"${compose[@]}" down -v >/dev/null 2>&1' EXIT
    "${compose[@]}" up -d --build --quiet-pull
    echo "== $task: USDC on the task's fork, at its latest block"
    "${compose[@]}" exec -T main timeout 90 ethm show 0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48
    "${compose[@]}" exec -T main timeout 90 ethm tail
  else
    folder=$(make "$task")
    docker build -q -t smoke-agent "$folder/environment"
    echo "== $task: Optimism's AnchorStateRegistry on mainnet"
    docker run --rm smoke-agent bash -c 'ethm --help >/dev/null && time timeout 120 ethm show 0xc004d3d0ead9d2f9cdf4f59704c869aca139b52e'
  fi
done
