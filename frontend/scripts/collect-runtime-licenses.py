#!/usr/bin/env python3
"""从构建产物推导运行时依赖清单。

**为什么要有这个脚本**：许可登记如果靠手工维护，一定会漂——包升级、
新增依赖、tree-shaking 变化，都可能让清单和产物对不上。而 ADR-014 定的
纪律是「运行时依赖登记在 config/license-whitelist.json（npm: 前缀）」，
登记不全就是没履行许可义务。

**判定依据**：sourcemap 的 sources 列出了产物里每一个模块的原始路径，
这是「产物实际包含哪些包」的权威事实。本脚本构建一份带 sourcemap 的产物
（输出到临时目录，不入库），据此算出清单，再与仓库里已登记的清单比对。

用法：
    python3 frontend/scripts/collect-runtime-licenses.py [--write] [--check]

    --write   用算出的清单覆盖 frontend/runtime-licenses.json
    --check   只校验：产物清单与已登记清单不一致时退出码非 0（给 CI 用）
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
FRONTEND = REPO / "frontend"
NM = FRONTEND / "node_modules"
RUNTIME_LICENSES = FRONTEND / "runtime-licenses.json"
WHITELIST = REPO / "config" / "license-whitelist.json"

# node_modules/<pkg>/ 的路径匹配。scoped 包是 @scope/pkg。
PKG_PATTERN = re.compile(r"node_modules/((?:@[^/]+/)?[^/]+)/")


def packages_in_bundle(dist_dir: Path) -> set[str]:
    """产物里实际包含的包（sourcemap 的 sources 是权威依据）。"""
    found: set[str] = set()
    for map_file in dist_dir.rglob("*.map"):
        data = json.loads(map_file.read_text(encoding="utf-8", errors="ignore"))
        for source in data.get("sources", []):
            match = PKG_PATTERN.search(source)
            if match:
                found.add(match.group(1))
    return found


def package_meta(name: str) -> dict:
    pkg_json = NM / name / "package.json"
    if not pkg_json.is_file():
        return {}
    data = json.loads(pkg_json.read_text())
    license_value = data.get("license")
    if isinstance(license_value, dict):
        license_value = license_value.get("type")
    return {
        "version": data.get("version"),
        "license": license_value or "UNKNOWN",
    }


def build_with_sourcemap() -> tuple[Path, Path]:
    """构建一份带 sourcemap 的产物到临时目录，返回 (dist_dir, tmp_root)。"""
    tmp_root = Path(tempfile.mkdtemp(prefix="pumice-licenses-"))
    out_dir = tmp_root / "dist"
    config = FRONTEND / "vite.config.ts"
    original = config.read_text()
    patched = original.replace("sourcemap: false,", "sourcemap: true,")
    patched = patched.replace(
        'outDir: "../src/pumice/ui/dist"', f'outDir: "{out_dir}"'
    )
    if patched == original:
        print("vite.config.ts 里找不到 sourcemap/outDir 配置，无法构建检查用产物", file=sys.stderr)
        shutil.rmtree(tmp_root, ignore_errors=True)
        raise SystemExit(2)

    backup = config.with_suffix(".ts.licenses-backup")
    try:
        config.write_text(patched)
        proc = subprocess.run(
            ["node", "node_modules/vite/bin/vite.js", "build"],
            cwd=FRONTEND,
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            print(proc.stdout[-2000:], proc.stderr[-2000:], file=sys.stderr)
            raise SystemExit(proc.returncode)
    finally:
        backup.write_text(original)
        config.write_text(original)
        if backup.exists():
            backup.unlink()
    return out_dir, tmp_root


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true", help="覆盖 runtime-licenses.json")
    parser.add_argument("--check", action="store_true", help="只校验一致性")
    args = parser.parse_args()

    dist_dir, tmp_root = build_with_sourcemap()
    try:
        packages = packages_in_bundle(dist_dir)
        if not packages:
            print("产物里没解析出任何包——sourcemap 可能没生成", file=sys.stderr)
            return 2

        computed = {}
        for name in sorted(packages):
            meta = package_meta(name)
            if not meta:
                print(f"  ! 产物里有 {name}，但 node_modules 里找不到", file=sys.stderr)
                continue
            computed[name] = meta

        if args.write:
            RUNTIME_LICENSES.write_text(
                json.dumps(computed, indent=2, ensure_ascii=False) + "\n"
            )
            print(f"已写入 {RUNTIME_LICENSES}（{len(computed)} 个包）")

        # 与白名单比对：产物里的每个包都要登记，且许可要在白名单内。
        whitelist = json.loads(WHITELIST.read_text())
        allowed = set(whitelist["default_licenses"])
        registered = {k[4:]: v for k, v in whitelist["components"].items() if k.startswith("npm:")}

        missing = sorted(set(computed) - set(registered))
        extra = sorted(set(registered) - set(computed))
        bad_license = {
            name: computed[name]["license"]
            for name in computed
            if name in registered and computed[name]["license"] not in allowed
        }

        if missing:
            print("产物里的包没登记进白名单（npm: 前缀）:", file=sys.stderr)
            for name in missing:
                print(f"  {name}", file=sys.stderr)
        if extra:
            print("白名单里登记了但产物里没有（tree-shake 掉了）:", file=sys.stderr)
            for name in extra:
                print(f"  {name}", file=sys.stderr)
        if bad_license:
            print("许可不在白名单内:", file=sys.stderr)
            for name, lic in bad_license.items():
                print(f"  {name}: {lic}", file=sys.stderr)

        if missing or extra or bad_license:
            if args.check:
                return 1
            return 1

        print(f"许可登记一致：产物 {len(computed)} 个包，白名单全部登记且许可合规")
        return 0
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
