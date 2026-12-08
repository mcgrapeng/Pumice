#!/usr/bin/env bash
# 双架构构建 + 每架构冒烟 + 导出交付物（ADR-008 细则 5/8）。
#
# 用法：scripts/build-image.sh <version>
#
# 前置：scripts/fetch-artifacts.sh 已为两个架构备好 dist/wheels 与 dist/debs。
# 构建阶段断网（--network=none），只消费本地产物。
# tag 只带版本号，不带 latest（NFR-OFF-5）。

set -euo pipefail

VERSION="${1:-}"
if [ -z "$VERSION" ]; then
  echo "用法: $0 <version>" >&2
  exit 2
fi

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

OUT="$ROOT/dist/images"
SMOKE="$ROOT/scripts/smoke.py"
mkdir -p "$OUT"

for arch in amd64 arm64; do
  IMAGE="pumice:$VERSION-$arch"

  echo "==> build linux/$arch"
  docker buildx build --platform "linux/$arch" --network=none --load --target runtime -t "$IMAGE" .

  echo "==> 冒烟 linux/$arch"
  docker run --rm --platform "linux/$arch" -v "$SMOKE:/tmp/smoke.py:ro" \
    "$IMAGE" python /tmp/smoke.py parse
  docker run --rm --platform "linux/$arch" -v "$SMOKE:/tmp/smoke.py:ro" \
    "$IMAGE" python /tmp/smoke.py pool
  docker run --rm --platform "linux/$arch" "$IMAGE" tesseract --list-langs

  echo "==> SBOM 与许可门禁 linux/$arch"
  docker run --rm --platform "linux/$arch" -v "$OUT:/out" \
    "$IMAGE" pumice-sbom generate --output "/out/SBOM-$arch.spdx"
  docker run --rm --platform "linux/$arch" -v "$OUT:/out" \
    "$IMAGE" pumice-sbom check "/out/SBOM-$arch.spdx"

  echo "==> 导出 linux/$arch"
  docker save "$IMAGE" -o "$OUT/pumice-$VERSION-$arch.tar"
  docker image inspect --format '{{.Id}}' "$IMAGE" > "$OUT/pumice-$VERSION-$arch.digest"

  # 例外组件镜像：客户点名才交付，产物齐了才出
  if compgen -G "dist/debs-exception/$arch/*.deb" > /dev/null; then
    echo "==> 例外组件镜像 linux/$arch"
    docker buildx build --platform "linux/$arch" --network=none --load \
      --target render -t "$IMAGE-render" .
    docker run --rm --platform "linux/$arch" -v "$SMOKE:/tmp/smoke.py:ro" \
      "$IMAGE-render" python /tmp/smoke.py pool
    docker save "$IMAGE-render" -o "$OUT/pumice-$VERSION-$arch-render.tar"
    docker image inspect --format '{{.Id}}' "$IMAGE-render" > "$OUT/pumice-$VERSION-$arch-render.digest"
  fi
done

echo "==> 第三方许可清单（与准入门禁同源）"
python3 - "$ROOT/config/license-whitelist.json" > "$OUT/THIRD-PARTY-LICENSES.txt" <<'PY'
import json
import sys

data = json.load(open(sys.argv[1], encoding="utf-8"))
print("Pumice 第三方许可清单")
print("许可白名单事实源：config/license-whitelist.json")
print()
print("[Python 组件]")
for name, license_id in sorted(data["components"].items()):
    print(f"  {name}: {license_id}")
print()
print("[系统二进制]")
for name, entry in sorted(data["system_binaries"].items()):
    print(f"  {name}: {entry['license_id']}（Debian 包 {entry['package']}）")
print()
print("[例外组件：不在默认镜像里，客户点名才装，许可义务自负]")
for name, entry in sorted(data["exception"].items()):
    print(f"  {name}: {entry['license_id']} —— {entry['note']}")
PY

echo "==> SHA256SUMS"
if command -v sha256sum >/dev/null 2>&1; then
  (cd "$OUT" && sha256sum $(ls | grep -v '^SHA256SUMS$') > SHA256SUMS)
else
  (cd "$OUT" && shasum -a 256 $(ls | grep -v '^SHA256SUMS$') > SHA256SUMS)
fi

echo "==> 交付物"
ls -1 "$OUT"
