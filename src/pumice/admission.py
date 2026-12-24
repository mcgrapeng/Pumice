"""组件准入（ADR-009）。

白名单文件是 SPDX 事实源：默认栈只放 permissive 许可，非白名单组件走例外通道
——客户点名才装，许可义务自负。加载点在这里卡一道（ADR-002 加载前检查）。

三条硬线：

- 许可不在白名单 → 拒载，报错里给出越界的 license_id。
- 外呼面没声明 → 拒载。声明了外呼的插件在气隙模式下也拒载。
- 例外组件必须在白名单文件里登记，且由客户在环境变量里点名。
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

ENV_WHITELIST = "PUMICE_LICENSE_WHITELIST"
ENV_AIRGAP = "PUMICE_AIRGAP"
ENV_EXCEPTION_PLUGINS = "PUMICE_ALLOW_EXCEPTION_PLUGINS"

_WHITELIST_NAME = "license-whitelist.json"


class AdmissionError(ValueError):
    """组件不满足准入条件。"""


@dataclass(frozen=True)
class Whitelist:
    """白名单文件的内容。"""

    default_licenses: frozenset[str]
    components: dict[str, str]
    system_binaries: dict[str, dict[str, str]]
    exception: dict[str, dict[str, str]]
    external_services: dict[str, dict[str, str]]


def whitelist_path() -> Path:
    """白名单文件位置。

    依次尝试：环境变量显式指定 → 当前工作目录的 config/ → 包内随包分发的
    副本 → 仓库根的 config/。

    包内副本（`pumice/data/license-whitelist.json`）是裸 `pip install` 形态
    的唯一指望：wheel 里没有仓库根，`config/` 不在旁边，容器镜像又靠
    `PUMICE_LICENSE_WHITELIST` 显式指定。三条路都断了时，准入闸门会把所有
    解析任务拒掉（AdmissionError），看上去像文档坏了。
    """
    raw = os.environ.get(ENV_WHITELIST, "").strip()
    if raw:
        return Path(raw).expanduser()
    candidates = (
        Path.cwd() / "config" / _WHITELIST_NAME,
        Path(__file__).resolve().parent / "data" / _WHITELIST_NAME,
        Path(__file__).resolve().parents[2] / "config" / _WHITELIST_NAME,
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


def load_whitelist(path: str | Path | None = None) -> Whitelist:
    target = Path(path) if path is not None else whitelist_path()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AdmissionError(f"读不到白名单文件 {target}: {exc}") from None
    return Whitelist(
        default_licenses=frozenset(raw.get("default_licenses", ())),
        components=dict(raw.get("components", {})),
        system_binaries=dict(raw.get("system_binaries", {})),
        exception=dict(raw.get("exception", {})),
        external_services={
            name: dict(entry)
            for name, entry in raw.get("external_services", {}).items()
            if not name.startswith("_")
        },
    )


def airgap_enabled() -> bool:
    """气隙模式：默认禁出网。Pumice 的开关只认 1/true（ADR-008 细则 3）。"""
    raw = os.environ.get(ENV_AIRGAP, "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def allowed_exception_plugins() -> frozenset[str]:
    """客户点名的例外组件。"""
    raw = os.environ.get(ENV_EXCEPTION_PLUGINS, "")
    return frozenset(part.strip() for part in raw.split(",") if part.strip())


def license_allowed(expression: str, allowed: frozenset[str]) -> bool:
    """SPDX 表达式是否落在许可集合内。

    AND 要求全部命中，OR 任一分支命中即可。未声明（空、NOASSERTION、NONE）
    一律不通过——「没查过」不等于「可以用」。
    """
    text = expression.strip()
    if not text or text.upper() in {"NOASSERTION", "NONE"}:
        return False
    for branch in re.split(r"\s+OR\s+", text, flags=re.IGNORECASE):
        parts = re.split(r"\s+AND\s+", branch, flags=re.IGNORECASE)
        if all(_license_id_allowed(part, allowed) for part in parts):
            return True
    return False


def _license_id_allowed(part: str, allowed: frozenset[str]) -> bool:
    token = part.strip()
    token = token.removesuffix("+")
    return token in allowed


def admit_plugin(spec, whitelist: Whitelist) -> None:
    """插件准入门禁。不满足就抛 AdmissionError，错误信息给出具体缺什么。"""
    if spec.egress is None:
        raise AdmissionError(f"插件 {spec.name!r} 必须声明外呼面（egress）")
    if spec.egress and airgap_enabled():
        raise AdmissionError(
            f"插件 {spec.name!r} 声明外呼 {list(spec.egress)}，气隙模式不允许加载"
        )
    if license_allowed(spec.license_id, whitelist.default_licenses):
        return
    if not spec.exception:
        raise AdmissionError(
            f"插件 {spec.name!r} 的 license_id {spec.license_id!r} 不在白名单内"
        )
    entry = whitelist.exception.get(spec.name)
    if entry is None:
        raise AdmissionError(
            f"插件 {spec.name!r} 是例外组件，白名单文件里没有登记"
        )
    if entry.get("license_id") != spec.license_id:
        raise AdmissionError(
            f"插件 {spec.name!r} 的 license_id {spec.license_id!r} "
            f"与白名单登记的 {entry.get('license_id')!r} 不一致"
        )
    if spec.name not in allowed_exception_plugins():
        raise AdmissionError(
            f"插件 {spec.name!r} 属例外组件，需在 {ENV_EXCEPTION_PLUGINS} 里点名才加载"
        )
