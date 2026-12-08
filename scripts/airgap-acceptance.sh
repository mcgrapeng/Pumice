#!/usr/bin/env bash
# 气隙验收（ADR-008 细则 7）：baseline / analytics-online-only / offline /
# offline-and-missing-models 四个场景。
#
# 用法：scripts/airgap-acceptance.sh <image>
#
# 外呼探针先在有网场景自证能连上，再在断网场景断言连不上——否则「零外发」是假阴性。

set -euo pipefail

IMAGE="${1:-}"
if [ -z "$IMAGE" ]; then
  echo "用法: $0 <image>" >&2
  exit 2
fi

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SMOKE="$ROOT/scripts/smoke.py"
PROBE="$ROOT/scripts/egress-probe.py"
PROBE_PORT="${PUMICE_PROBE_PORT:-18099}"
LISTENER_PID=""

cleanup() {
  if [ -n "$LISTENER_PID" ]; then
    kill "$LISTENER_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT

# 镜像的架构就是运行平台：跨架构时 docker 自己不会挑对
PLATFORM="$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$IMAGE" 2>/dev/null || true)"
PLATFORM_ARGS=()
if [ -n "$PLATFORM" ]; then
  PLATFORM_ARGS=(--platform "$PLATFORM")
fi

start_listener() {
  python3 -m http.server "$PROBE_PORT" --bind 0.0.0.0 >/dev/null 2>&1 &
  LISTENER_PID=$!
  for _ in $(seq 1 25); do
    if python3 -c "import socket,sys; s=socket.socket(); s.settimeout(1); sys.exit(s.connect_ex(('127.0.0.1',$PROBE_PORT)))"; then
      return 0
    fi
    sleep 0.2
  done
  echo "探针监听器没起来" >&2
  return 1
}

probe() {
  # host-gateway：Linux CI runner 上没有现成的 host.docker.internal
  docker run --rm "${PLATFORM_ARGS[@]}" "$@" --add-host host.docker.internal:host-gateway \
    -v "$PROBE:/tmp/probe.py:ro" \
    "$IMAGE" python /tmp/probe.py host.docker.internal "$PROBE_PORT"
}

scenario_baseline() {
  echo "--- 场景 baseline：解析跑通"
  docker run --rm "${PLATFORM_ARGS[@]}" -v "$SMOKE:/tmp/smoke.py:ro" "$IMAGE" python /tmp/smoke.py parse
}

scenario_analytics_online_only() {
  echo "--- 场景 analytics-online-only：探针得能抓到外呼"
  start_listener
  if ! probe; then
    echo "探针连不上：验收脚本本身失效，后面的「零外发」不作数" >&2
    return 1
  fi
  echo "探针确认能抓到外呼"
}

scenario_offline() {
  echo "--- 场景 offline：断网解析 + 零外发"
  docker run --rm "${PLATFORM_ARGS[@]}" --network=none -v "$SMOKE:/tmp/smoke.py:ro" \
    "$IMAGE" python /tmp/smoke.py parse
  if probe --network=none; then
    echo "断网容器里居然连上了：网络隔离没生效" >&2
    return 1
  fi
  echo "断网容器零外发"

  local env_dump
  env_dump="$(docker run --rm "${PLATFORM_ARGS[@]}" --network=none "$IMAGE" env)"
  local name
  for name in HF_HUB_OFFLINE TRANSFORMERS_OFFLINE HF_HUB_DISABLE_TELEMETRY \
    HF_HUB_DISABLE_UPDATE_CHECK HF_HUB_DISABLE_XET DO_NOT_TRACK SCARF_NO_ANALYTICS \
    MINERU_TELEMETRY_DISABLED VLLM_NO_USAGE_STATS ORT_DISABLE_TELEMETRY \
    UNSTRUCTURED_DISABLE_NOTICE; do
    if ! echo "$env_dump" | grep -q "^$name=1$"; then
      echo "镜像里缺离线开关 $name" >&2
      return 1
    fi
  done
  echo "离线开关已写死在镜像里"
}

scenario_offline_missing_models() {
  echo "--- 场景 offline-and-missing-models：缺模型要快速失败"
  local empty output started elapsed
  empty="$(mktemp -d)"
  started="$(date +%s)"
  output="$(docker run --rm "${PLATFORM_ARGS[@]}" --network=none \
    -v "$SMOKE:/tmp/smoke.py:ro" \
    -v "$empty:/usr/share/tesseract-ocr/5/tessdata:ro" \
    "$IMAGE" python /tmp/smoke.py ocr-fail)"
  elapsed=$(( $(date +%s) - started ))
  echo "$output"
  if ! echo "$output" | grep -q '"failed": true'; then
    echo "缺模型时竟然解析成功了" >&2
    rm -rf "$empty"
    return 1
  fi
  if [ "$elapsed" -ge 30 ]; then
    echo "缺模型时耗时 ${elapsed}s，不算快速失败" >&2
    rm -rf "$empty"
    return 1
  fi
  rm -rf "$empty"
  if probe --network=none; then
    echo "缺模型场景里居然连上了：零外发不成立" >&2
    return 1
  fi
  echo "缺模型快速失败且零外发"
}

scenario_baseline
scenario_analytics_online_only
scenario_offline
scenario_offline_missing_models

echo "气隙验收通过：$IMAGE"
