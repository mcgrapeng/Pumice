"""交付镜像的依赖闭包与许可推导测试。

**这些缺口都是在真机验证里抓到的**——本机开发环境什么都有，交付镜像
里缺了才发现：

1. `markdown-it-py` / `pdfplumber` 加进了 pyproject 但**忘了加进锁定
   清单** → 镜像构建失败（`Could not find a version that satisfies`）
2. `pdfplumber` 是渲染定位的实现依赖，但没进运行时依赖 → 镜像里
   渲染定位静默失效
3. `pypdfium2` 的元数据既无 SPDX 表达式也无分类器 → SBOM 判
   「许可未查明」，门禁失败

钉住的是「清单与运行时依赖一致」「许可能从可靠依据推导出来」。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, cast

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _pyproject_dependencies() -> list[str]:
    import tomllib

    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return list(data["project"]["dependencies"])


def _lock_requirements() -> list[str]:
    text = (ROOT / "config" / "requirements.lock.txt").read_text(encoding="utf-8")
    out: list[str] = []
    for line in text.splitlines():
        match = re.match(r"^([A-Za-z0-9_.-]+)==", line.strip())
        if match:
            out.append(match.group(1).lower().replace("_", "-").replace(".", "-"))
    return out


def test_every_runtime_dependency_is_in_the_lock_file():
    """运行时依赖必须都在锁定清单里。

    清单漏了，镜像构建阶段就会失败（`pip install --no-index` 找不到），
    而本机开发环境什么都有——只有真机构建才暴露。
    """
    locked = set(_lock_requirements())
    missing = []
    for spec in _pyproject_dependencies():
        name = re.split(r"[<>=!~\[]", spec, maxsplit=1)[0].strip().lower()
        name = name.replace("_", "-").replace(".", "-")
        if name not in locked:
            missing.append(name)
    assert not missing, f"运行时依赖没进锁定清单：{missing}"


def test_render_locate_dependencies_are_runtime_dependencies():
    """渲染定位依赖必须在运行时依赖里。

    它是交付镜像里的正式能力（Office 文档的坐标），缺了会静默失效——
    渲染定位失败只记 warning，解析照样「成功」。
    """
    names = {
        re.split(r"[<>=!~\[]", spec, maxsplit=1)[0].strip().lower()
        for spec in _pyproject_dependencies()
    }
    assert "pdfplumber" in names


def test_markdown_dependency_is_locked():
    """Markdown 插件的依赖（UG-18 引入）必须锁定。"""
    assert "markdown-it-py" in set(_lock_requirements())
    assert "mdurl" in set(_lock_requirements())


def test_license_can_be_derived_from_distributed_license_files():
    """许可能从随包分发的许可文件推导出来。

    有些包的元数据既没有 PEP 639 的 `License-Expression`，旧 `License`
    字段也不是合法表达式，分类器也没有——这时唯一可靠的依据是 wheel
    里实际分发的许可文件。
    """
    from pumice.sbom import license_from_files

    class _FakeMeta(dict):
        def get_all(self, key):
            value = self.get(key) or []
            return value if isinstance(value, list) else [value]

    class _FakeDist:
        metadata = _FakeMeta(
            {
                "Name": "demo",
                "License-File": [
                    "LICENSES/Apache-2.0.txt",
                    "LICENSES/BSD-3-Clause.txt",
                    "LICENSES/CC-BY-4.0.txt",
                    "data/other.txt",
                ],
            }
        )

    derived = license_from_files(cast(Any, _FakeDist()))
    assert derived == "Apache-2.0 AND BSD-3-Clause AND CC-BY-4.0"


def test_license_files_do_not_get_guessed_from_unknown_names():
    """认不出的许可文件名不猜——猜错比查不到更危险。"""
    from pumice.sbom import license_from_files

    class _FakeMeta(dict):
        def get_all(self, key):
            value = self.get(key) or []
            return value if isinstance(value, list) else [value]

    class _FakeDist:
        metadata = _FakeMeta(
            {"Name": "demo", "License-File": ["LICENSE", "COPYING", "NOTICE"]}
        )

    assert license_from_files(cast(Any, _FakeDist())) == ""


def test_whitelist_covers_pypdfium2_real_license_bundle():
    """pypdfium2 的 wheel 里同时分发 Apache-2.0、BSD-3-Clause、CC-BY-4.0。

    白名单只登记前两个会让 SBOM 门禁判「许可漂移」——那是**真的**漂移，
    不是误报。
    """
    import json

    whitelist = json.loads(
        (ROOT / "config" / "license-whitelist.json").read_text(encoding="utf-8")
    )
    registered = whitelist["components"]["pypdfium2"]
    assert "CC-BY-4.0" in registered
    assert "CC-BY-4.0" in whitelist["default_licenses"]


def test_packaged_whitelist_copy_matches_the_source_of_truth():
    """包内那份白名单副本必须与 `config/` 里的事实源逐字节一致。

    裸 `pip install` 之后 `config/` 不在旁边（wheel 里没有仓库根），
    准入闸门只能读包内副本。副本一旦漂移——比如新登记了 npm 依赖却忘了
    同步——客户机就会按旧许可集做准入判定：要么误拒合法插件，要么漏放
    越界组件。后者更糟。

    所以两份必须是同一份内容，不是一份快照。
    """
    source = (ROOT / "config" / "license-whitelist.json").read_text(encoding="utf-8")
    packaged = (ROOT / "src" / "pumice" / "data" / "license-whitelist.json").read_text(
        encoding="utf-8"
    )
    assert packaged == source, (
        "包内白名单副本与 config/license-whitelist.json 不一致——"
        "改了事实源要同步副本（cp config/license-whitelist.json "
        "src/pumice/data/license-whitelist.json）"
    )


def test_whitelist_resolves_without_a_repository_checkout():
    """白名单路径解析必须能在没有仓库根的情况下命中包内副本。

    裸 wheel 安装后从任意目录启动：`Path.cwd()/config/` 与
    `parents[2]/config/` 都读不到，只有包内副本可用。读不到的后果是
    准入闸门把所有解析任务拒掉（AdmissionError），报错还长得像「文档
    坏了」。
    """
    from pumice.admission import whitelist_path

    resolved = whitelist_path()
    assert resolved.is_file(), f"解析出的白名单路径不存在：{resolved}"
    assert resolved.name == "license-whitelist.json"

    # 环境变量仍然优先——客户可以用它指向自己的许可集。
    import os

    from pumice import admission

    original = os.environ.get(admission.ENV_WHITELIST)
    try:
        os.environ[admission.ENV_WHITELIST] = "/nonexistent/custom.json"
        assert admission.whitelist_path() == admission.Path("/nonexistent/custom.json")
    finally:
        if original is None:
            os.environ.pop(admission.ENV_WHITELIST, None)
        else:
            os.environ[admission.ENV_WHITELIST] = original


@pytest.mark.parametrize("arch", ["amd64", "arm64"])
def test_offline_artifacts_cover_the_lock_file(arch):
    """产物目录里必须有锁定清单要求的每个包。

    产物是联网机按清单拉的；清单改了而产物没重拉，镜像构建就失败。
    """
    directory = ROOT / "dist" / "wheels" / arch
    if not directory.is_dir():
        pytest.skip("本机没有该架构的产物")
    have = {
        wheel.name.split("-")[0].lower().replace("_", "-").replace(".", "-")
        for wheel in directory.glob("*.whl")
    }
    missing = [name for name in _lock_requirements() if name not in have]
    assert not missing, f"{arch} 产物缺：{missing}"
