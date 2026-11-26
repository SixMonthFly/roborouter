#!/usr/bin/env bash
# 一键起全套：网关 + 五个叶子 + 控制台。
# 控制台退出时，其余进程一起收掉。

set -u
cd "$(dirname "$0")/.."

PIDS=()
cleanup() {
  echo ""
  echo "正在关闭……"
  for pid in "${PIDS[@]:-}"; do
    kill "$pid" 2>/dev/null || true
  done
  wait 2>/dev/null || true
}
trap cleanup EXIT INT TERM

python3 -m gateway.main &
PIDS+=($!)

sleep 0.8

for leaf in dialogue navigation perception motion manipulation; do
  python3 -m leaves."$leaf".main &
  PIDS+=($!)
done

sleep 0.8

python3 -m console.cli
