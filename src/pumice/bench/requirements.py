"""从插件声明推导「缺什么、影响哪些能力」。

为什么要推导而不是手写映射：插件侧已经用 `PluginSpec.requires_external`
声明了外部二进制依赖（ADR-002 的加载前检查）。报告若另维护一张
「二进制 → 影响哪些检查项」的映射表，新增插件时就会漏改 —— 客户看到
「扫描件未执行」却不知道为什么，也拿不到该装什么。

所以这里直接读插件声明：缺哪个二进制 → 哪些插件因此不可用 → 这些
插件覆盖哪些格式。插件改了声明，报告自动跟着变。
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field

# 外部二进制的展示名与安装指引。键是二进制名，值是 (展示名, 装法)。
# 装法只对「例外组件」有意义 —— 默认镜像按 ADR-009 不含它们。
_BINARY_GUIDE: dict[str, tuple[str, str]] = {
    "pdftoppm": (
        "pdftoppm（poppler-utils）",
        "用例外组件镜像 `docker build --target render -t pumice:render .`"
        "（构建前先跑 `scripts/fetch-artifacts.sh linux/amd64 exception` 拉取产物）",
    ),
    "soffice": (
        "soffice（LibreOffice）",
        "用例外组件镜像 `docker build --target render -t pumice:render .`"
        "（构建前先跑 `scripts/fetch-artifacts.sh linux/amd64 exception` 拉取产物）",
    ),
    "tesseract": (
        "tesseract（含 chi_sim 语言包）",
        "默认镜像已含 tesseract；若客户自行精简过镜像，"
        "请装回 `tesseract-ocr` 与 `tesseract-ocr-chi-sim`",
    ),
    "pdftotext": (
        "pdftotext（poppler-utils）",
        "用例外组件镜像 `docker build --target render -t pumice:render .`"
        "（构建前先跑 `scripts/fetch-artifacts.sh linux/amd64 exception` 拉取产物）",
    ),
}


@dataclass
class MissingRequirement:
    """一个缺失的外部依赖及其影响面。"""

    binary: str
    display: str
    remedy: str
    plugins: list[str] = field(default_factory=list)
    formats: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            "binary": self.binary,
            "display": self.display,
            "remedy": self.remedy,
            "plugins": list(self.plugins),
            "formats": list(self.formats),
        }


def missing_requirements() -> list[MissingRequirement]:
    """列出当前环境缺失的外部依赖及其影响面。

    数据来源是插件自己的声明，不是手写映射：某个插件声明了
    `requires_external=("pdftoppm",)`，那 pdftoppm 缺失就会连带影响
    这个插件覆盖的格式。插件新增或改声明，这里自动跟着变。
    """
    from pumice.plugins.registry import CANDIDATES, load_modules

    load_modules()

    by_binary: dict[str, MissingRequirement] = {}
    for spec in sorted(CANDIDATES.values(), key=lambda item: item.name):
        for binary in spec.requires_external:
            if shutil.which(binary) is not None:
                continue
            display, remedy = _BINARY_GUIDE.get(
                binary, (binary, "安装该外部依赖后重跑体检报告")
            )
            item = by_binary.get(binary)
            if item is None:
                item = MissingRequirement(
                    binary=binary, display=display, remedy=remedy
                )
                by_binary[binary] = item
            if spec.name not in item.plugins:
                item.plugins.append(spec.name)
            for fmt in spec.formats:
                if fmt not in item.formats:
                    item.formats.append(fmt)
    for item in by_binary.values():
        item.plugins.sort()
        item.formats.sort()
    return [by_binary[key] for key in sorted(by_binary)]


def format_label(formats: list[str]) -> str:
    """把格式 id 列表变成人读的说明。"""
    if not formats:
        return "（无关联格式）"
    if len(formats) > 6:
        head = "、".join(formats[:6])
        return f"{head} 等 {len(formats)} 种格式"
    return "、".join(formats)
