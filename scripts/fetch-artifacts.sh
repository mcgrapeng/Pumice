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
  docker run --rm --platform "$PLATFORM" -v "$ROOT:/work" -w /work "$BASE_IMAGE" \
    sh -c "apt-get update && apt-get install -y --download-only --no-install-recommends \
      -o Dir::Cache::archives=/work/dist/debs-exception/$ARCH \
      libreoffice-core poppler-utils"
fi

echo "==> 产物清单"
find "$ROOT/dist" -maxdepth 3 -type d \( \
  -path '*/wheels/*' -o -path '*/debs/*' -o -path '*/debs-exception/*' \) -print
