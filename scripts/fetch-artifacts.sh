#!/usr/bin/env bash
# 联网机预置离线产物（ADR-008 两段式构建的第一段）。
#
# 产出 dist/wheels/<arch>/ 与 dist/debs/<arch>/；镜像构建阶段断网，只吃这些本地产物。
#
# 用法：scripts/fetch-artifacts.sh linux/amd64 [exception]

set -euo pipefail

PLATFORM="${1:-}"
EXTRA="${2:-}"
if [ -z "$PLATFORM" ]; then
  echo "用法: $0 <linux/amd64|linux/arm64> [exception]" >&2
  exit 2
fi

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ARCH="${PLATFORM#linux/}"
BASE_IMAGE="python:3.13-slim"

WHEEL_DIR="$ROOT/dist/wheels/$ARCH"
DEB_DIR="$ROOT/dist/debs/$ARCH"
EXC_DIR="$ROOT/dist/debs-exception/$ARCH"

mkdir -p "$WHEEL_DIR" "$DEB_DIR" "$EXC_DIR"

echo "==> wheels: $PLATFORM"
docker run --rm --platform "$PLATFORM" -v "$ROOT:/work" -w /work "$BASE_IMAGE" \
  sh -c "pip download --only-binary=:all: --dest dist/wheels/$ARCH -r config/requirements.lock.txt"

echo "==> debs: $PLATFORM"
docker run --rm --platform "$PLATFORM" -v "$ROOT:/work" -w /work "$BASE_IMAGE" \
  sh -c "apt-get update && apt-get install -y --download-only --no-install-recommends \
    -o Dir::Cache::archives=/work/dist/debs/$ARCH \
    tesseract-ocr tesseract-ocr-chi-sim tesseract-ocr-eng \
    fonts-noto-cjk fonts-ipafont-gothic fonts-ipafont-mincho fonts-wqy-zenhei fontconfig"

if [ "$EXTRA" = "exception" ]; then
  echo "==> 例外组件 debs: $PLATFORM"
  # **必须带格式包**：libreoffice-core 只有框架，没有 Writer/Calc/Impress——
  # 装上它 soffice 也能启动，但任何文档都报 "source file could not be loaded"
  # （实测：docx/odt 全失败）。三个格式包对应 docx/xlsx/pptx 的导入导出。
  docker run --rm --platform "$PLATFORM" -v "$ROOT:/work" -w /work "$BASE_IMAGE" \
    sh -c "apt-get update && apt-get install -y --download-only --no-install-recommends \
      -o Dir::Cache::archives=/work/dist/debs-exception/$ARCH \
      libreoffice-core libreoffice-writer libreoffice-calc libreoffice-impress \
      libreoffice-java-common poppler-utils"
fi

echo "==> collector: $PLATFORM"
# ADR-010 决策 6：OTel Collector 是运行组件，必须进离线交付物（气隙里不能联网拉）。
# 官方二进制 tar（Apache-2.0），解出单文件 otelcol 到 dist/collector/<arch>/。
COLLECTOR_VERSION="${OTELCOL_VERSION:-0.167.0}"
COLLECTOR_DIR="$ROOT/dist/collector/$ARCH"
mkdir -p "$COLLECTOR_DIR"
if [ ! -x "$COLLECTOR_DIR/otelcol" ]; then
  TMP=$(mktemp -d)
  curl -sSL -o "$TMP/otelcol.tgz" \
    "https://github.com/open-telemetry/opentelemetry-collector-releases/releases/download/v${COLLECTOR_VERSION}/otelcol_${COLLECTOR_VERSION}_linux_${ARCH}.tar.gz"
  tar xzf "$TMP/otelcol.tgz" -C "$TMP" otelcol
  install -m 0755 "$TMP/otelcol" "$COLLECTOR_DIR/otelcol"
  rm -rf "$TMP"
fi

echo "==> 产物清单"
find "$ROOT/dist" -maxdepth 3 -type d \( \
  -path '*/wheels/*' -o -path '*/debs/*' -o -path '*/debs-exception/*' -o -path '*/collector/*' \) -print
