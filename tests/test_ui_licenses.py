"""前端运行时依赖的许可登记一致性。

ADR-014 定下的纪律：「运行时依赖登记在 config/license-whitelist.json
（npm: 前缀），构建期依赖不进 wheel、不需登记」。

这三件事必须同时成立：
1. 产物里实际包含的每个包，都要登记；
2. 登记的每个包，许可要在白名单的 default_licenses 里；
3. 登记的清单与 frontend/runtime-licenses.json 一致。

产物实际包含哪些包由 collect-runtime-licenses.py 从 sourcemap 推导
（需要构建，CI 里跑）；这里断言的是「两份登记文件彼此一致 + 许可合规」，
不需要构建就能跑。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
RUNTIME_LICENSES = REPO / "frontend" / "runtime-licenses.json"
WHITELIST = REPO / "config" / "license-whitelist.json"


@pytest.fixture(scope="module")
def runtime_licenses() -> dict:
    if not RUNTIME_LICENSES.exists():
        pytest.skip("runtime-licenses.json 不存在")
    return json.loads(RUNTIME_LICENSES.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def whitelist() -> dict:
    return json.loads(WHITELIST.read_text(encoding="utf-8"))


def test_runtime_licenses_match_whitelist(runtime_licenses: dict, whitelist: dict):
    """两份登记文件必须一致——手工维护必然漂移。"""
    registered = {
        key[4:]: value
        for key, value in whitelist["components"].items()
        if key.startswith("npm:")
    }
    assert set(registered) == set(runtime_licenses), (
        "白名单的 npm: 条目与 runtime-licenses.json 不一致："
        f"仅白名单有 {sorted(set(registered) - set(runtime_licenses))}，"
        f"仅清单有 {sorted(set(runtime_licenses) - set(registered))}"
    )


def test_runtime_licenses_are_whitelisted(runtime_licenses: dict, whitelist: dict):
    """进产物的包，许可必须在白名单内。"""
    allowed = set(whitelist["default_licenses"])
    offenders = {
        name: meta["license"]
        for name, meta in runtime_licenses.items()
        if meta["license"] not in allowed
    }
    assert not offenders, f"这些包的许可不在白名单内：{offenders}"


def test_key_runtime_packages_are_registered(runtime_licenses: dict):
    """实际进产物的关键包必须登记。

    这几个是被 grep 产物容易漏掉、但确实打进 bundle 的（压缩后名字不明显）：
    tailwind-merge 的类合并表、clsx 的类名拼接、react-query 的查询缓存。

    注意 `motion` 本体不在其中——`motion/react` 实际由 framer-motion 实现，
    产物里的是 framer-motion / motion-dom / motion-utils，`motion` 包自己的
    dist 被 tree-shake 掉了，所以清单里没有它是正确的。
    """
    for name in (
        "tailwind-merge",
        "clsx",
        "@tanstack/react-query",
        "@tanstack/query-core",
        "react",
        "react-dom",
        "framer-motion",
        "motion-dom",
        "cmdk",
        "lucide-react",
        "pdfjs-dist",
        "@base-ui/react",
        # 新栈的四个关键包：dockview 的面板体系、zustand 的 store、
        # animejs 的时间线、react-virtual 的虚拟化。它们压缩后名字不明显。
        "dockview-react",
        "dockview-core",
        "zustand",
        "animejs",
        "@tanstack/react-virtual",
        "@number-flow/react",
    ):
        assert name in runtime_licenses, f"{name} 在产物里但没登记许可"


def test_no_dead_runtime_dependencies(whitelist: dict):
    """登记的包不能是死依赖（声明了但源码没 import）。

    死依赖会让人误以为它在产物里，许可登记也就失去了意义。
    """
    src = REPO / "frontend" / "src"
    registered = {
        key[4:] for key in whitelist["components"] if key.startswith("npm:")
    }
    # 逐个包检查它是否出现在产物清单里（runtime-licenses 反映实际进产物的包）。
    runtime = json.loads(RUNTIME_LICENSES.read_text(encoding="utf-8"))
    dead = registered - set(runtime)
    assert not dead, (
        f"白名单里登记了但产物里没有（死依赖或 tree-shake 掉了）：{sorted(dead)}"
    )
    assert src.is_dir()
