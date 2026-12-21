#!/usr/bin/env python3
"""补齐离线产物里缺的 wheel。

**为什么需要这个脚本**：产物目录 `dist/wheels/` 是联网机按当时的
`config/requirements.lock.txt` 拉的。依赖清单改了（新增引擎依赖）而产物
没重新拉，交付镜像就会构建失败——实测报
`ERROR: Could not find a version that satisfies the requirement
pdf-inspector>=1.27`。

**为什么不直接跑 fetch-artifacts.sh**：那个脚本在容器里用 pip 下载，
而某些网络环境（代理 TLS 中间人证书不被 Python 信任）会让 pip 失败。
本脚本用 urllib 走系统证书，并带重试。

用法：

    python scripts/fetch_missing_wheels.py --check          # 只查缺什么
    python scripts/fetch_missing_wheels.py --arch arm64     # 补某个架构
    python scripts/fetch_missing_wheels.py --arch all        # 补所有架构

只补**清单里有、产物里没有**的包——已有的不重复下载。
"""

from __future__ import annotations

import argparse
import json
import re
import ssl
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "config" / "requirements.lock.txt"
ARCHES = ("amd64", "arm64")

# 平台 → 架构关键词。**不能精确匹配平台串**：编译扩展的平台标签带
# manylinux 版本号（`manylinux_2_27_x86_64`、`manylinux2014_aarch64`），
# 不同包用的轮次不一样。要匹配的是**架构**。
_ARCH_TAGS = {
    "amd64": ("x86_64", "amd64"),
    "arm64": ("aarch64", "arm64"),
}
# Python 标签：镜像基线是 python:3.13-slim。
_PY_TAG = "cp313"


def read_requirements() -> list[str]:
    """读锁定清单里的包名与版本。"""
    out: list[str] = []
    for line in LOCK.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.match(r"^([A-Za-z0-9_.-]+)==([^\s;]+)", line)
        if match:
            out.append(f"{match.group(1)}=={match.group(2)}")
    return out


def installed_packages(arch: str) -> set[str]:
    """产物目录里已有的包名（归一化成 PyPI 风格）。"""
    directory = ROOT / "dist" / "wheels" / arch
    names: set[str] = set()
    if not directory.is_dir():
        return names
    for wheel in directory.glob("*.whl"):
        names.add(normalized(wheel.name.split("-")[0]))
    return names


def normalized(name: str) -> str:
    """按 PEP 503 归一化包名。

    连字符、下划线、点号在包名里等价（`pdfminer.six` 与 `pdfminer_six` 是
    同一个包）。不归一化就会把已下载的包判成「缺失」。
    """
    base = name.split("==")[0].lower()
    return base.replace("_", "-").replace(".", "-")


def missing_packages(arch: str, requirements: list[str]) -> list[str]:
    have = installed_packages(arch)
    return [req for req in requirements if normalized(req) not in have]


def _ssl_context() -> ssl.SSLContext | None:
    """构造一个信任系统证书的 SSL 上下文。

    macOS 上 Python 自带的 CA 集里**没有**钥匙串里的根证书，走代理时
    会报 `CERTIFICATE_VERIFY_FAILED`（curl 用的是系统钥匙串，所以 curl
    能通、Python 不能）。这里把系统钥匙串导出来给 Python 用。

    Linux 上系统 CA 本来就在 `/etc/ssl/certs`，不需要额外处理。
    """
    if sys.platform != "darwin":
        return None
    # 优先用系统钥匙串（macOS 的根证书事实源）；钥匙串不可读时退回
    # /etc/ssl/cert.pem（Homebrew / Python 发行版装的 CA bundle）。
    for pem in (_keychain_pem(), _ca_bundle_pem()):
        if pem is None:
            continue
        context = ssl.create_default_context()
        try:
            context.load_verify_locations(cadata=pem)
        except ssl.SSLError:
            continue
        return context
    return None


def _ca_bundle_pem() -> str | None:
    """常见的 CA bundle 路径。"""
    for candidate in ("/etc/ssl/cert.pem", "/etc/pki/tls/certs/ca-bundle.crt"):
        path = Path(candidate)
        if not path.exists():
            continue
        try:
            pem = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "BEGIN CERTIFICATE" in pem:
            return pem
    return None


def _keychain_pem() -> str | None:
    """macOS 系统钥匙串里的根证书。"""
    keychain = Path("/System/Library/Keychains/SystemRootCertificates.keychain")
    if not keychain.exists():
        return None
    try:
        pem = subprocess.run(
            [
                "security",
                "find-certificate",
                "-a",
                "-p",
                str(keychain),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    if "BEGIN CERTIFICATE" not in pem:
        return None
    return pem


def _opener(context: ssl.SSLContext | None) -> urllib.request.OpenerDirector:
    if context is None:
        return urllib.request.build_opener()
    return urllib.request.build_opener(urllib.request.HTTPSHandler(context=context))


def _fetch_json(url: str, retries: int = 20) -> dict:
    """带重试地取 JSON。代理链路偶尔会断，重试能救回大部分情况。"""
    opener = _opener(_ssl_context())
    last: Exception | None = None
    for _attempt in range(retries):
        try:
            with opener.open(url, timeout=45) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001 - 网络错误一律重试
            last = exc
            time.sleep(1.5)
    raise RuntimeError(f"取不到 {url}: {last}")


def _download(url: str, target: Path, retries: int = 20) -> bool:
    """带重试地下载一个文件。"""
    opener = _opener(_ssl_context())
    for _attempt in range(retries):
        try:
            with opener.open(url, timeout=90) as resp:
                data = resp.read()
            if data[:2] != b"PK":
                continue
            target.write_bytes(data)
            return True
        except Exception:  # noqa: BLE001 - 网络错误一律重试
            time.sleep(1.5)
    return False


def pick_wheel(payload: dict, arch: str, py_tag: str) -> str | None:
    """在 PyPI 的产物列表里挑出适配该架构与 Python 版本的 wheel URL。

    三种形态都要认：

    - `py3-none-any` —— 纯 Python 包，与架构无关
    - `cp38-abi3-<platform>` —— stable ABI，一个 wheel 通吃 Python 3.x
    - `cp313-cp313-<platform>` —— 编译扩展，绑定具体 CPython 小版本

    **平台按架构匹配，不按平台串精确匹配**：编译扩展的平台标签带
    manylinux 版本号（`manylinux_2_27_x86_64`、`manylinux2014_aarch64`），
    不同包用的轮次不一样——精确匹配会漏掉一半。
    """
    arch_tags = _ARCH_TAGS[arch]
    candidates: list[tuple[int, str]] = []
    for entry in payload.get("urls", []):
        name = entry.get("filename", "")
        if not name.endswith(".whl"):
            continue
        parts = name[:-4].split("-")
        if len(parts) < 3:
            continue
        python_tags = parts[-3].split(".")
        abi_tags = parts[-2].split(".")
        platform = parts[-1]
        # 纯 Python 包：平台段就是 `any`，与架构无关
        if platform == "any":
            candidates.append((0, entry.get("url", "")))
            continue
        # **只认 Linux 平台**：架构关键词会误匹配别的平台
        # （`ios_13_0_x86_64` 里也有 x86_64、`macosx_11_0_arm64` 里也有 arm64）。
        if "linux" not in platform:
            continue
        # musllinux 是 musl libc，与 glibc 不兼容——排除
        if "musllinux" in platform:
            continue
        if not any(tag in platform for tag in arch_tags):
            continue
        # Python 标签要含目标版本，或含通用的 py3；abi3 轮次用 cp38 这类
        # **最低支持版本**标注——它兼容所有更新的 CPython 3.x。
        if "abi3" in abi_tags:
            pass
        elif py_tag not in python_tags and "py3" not in python_tags:
            continue
        # abi3 优先（一个 wheel 通吃所有 CPython 3.x）
        score = 0 if "abi3" in abi_tags else 1
        candidates.append((score, entry.get("url", "")))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="补齐离线产物里缺的 wheel")
    parser.add_argument("--arch", choices=(*ARCHES, "all"), default="all")
    parser.add_argument("--check", action="store_true", help="只查缺什么，不下载")
    args = parser.parse_args(argv)

    requirements = read_requirements()
    arches = ARCHES if args.arch == "all" else (args.arch,)
    failures = 0

    for arch in arches:
        missing = missing_packages(arch, requirements)
        if not missing:
            print(f"[{arch}] 产物齐全（{len(requirements)} 项）")
            continue
        print(f"[{arch}] 缺 {len(missing)} 项：{', '.join(normalized(r) for r in missing)}")
        if args.check:
            continue
        for requirement in missing:
            name, version = requirement.split("==", 1)
            payload = _fetch_json(f"https://pypi.org/pypi/{name}/{version}/json")
            url = pick_wheel(payload, arch, _PY_TAG)
            if not url:
                print(f"  ✗ {name}=={version}：没有适配 {arch} 的 cp313 wheel")
                failures += 1
                continue
            filename = url.rsplit("/", 1)[-1]
            target = ROOT / "dist" / "wheels" / arch / filename
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                print(f"  · {filename} 已存在")
                continue
            if _download(url, target):
                print(f"  ✓ {filename}（{target.stat().st_size} 字节）")
            else:
                print(f"  ✗ {filename} 下载失败")
                failures += 1
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
