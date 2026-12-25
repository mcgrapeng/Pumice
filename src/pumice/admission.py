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

    AND 要求全部命中，OR 任一分支命中即可，括号改变结合顺序（SPDX 优先级：
    `WITH` > `AND` > `OR`）。未声明（空、NOASSERTION、NONE）一律不通过——
    「没查过」不等于「可以用」。

    **解析不了就拒**：括号不配对、空括号、尾部悬空运算符、空格分隔的多 token
    一律返回 False。许可门禁宁可误拒也不能误放——误拒只是让人补登记，误放是
    把 GPL 组件装进私有化镜像。

    `WITH` 例外（`MIT WITH Classpath-exception-2.0`）当**一个整体**查白名单，
    不拆开看 base——例外会改变义务（Classpath exception 豁免源码传染），
    拆开判断等于把「带例外的 GPL」按「普通 GPL」放行。要放行就整体登记。
    """
    text = expression.strip()
    if not text or text.upper() in {"NOASSERTION", "NONE"}:
        return False
    tokens = _spdx_tokens(text)
    if not tokens:
        return False
    parser = _SpdxParser(tokens, allowed)
    try:
        value = parser.parse_or()
    except _SpdxSyntaxError:
        return False
    # 必须消费完所有 token——否则 `MIT AND` 这种悬空尾会被当成合法。
    return value and parser.at_end()


#: SPDX 表达式的 token：括号、运算符、许可 id（`[A-Za-z0-9.\-+]`）。
#: 运算符大小写不敏感（实际数据里 `and` / `or` 都出现过），但 **license id
#: 大小写敏感**——`mit` 不等于 `MIT`，查白名单时按原样比。
_SPDX_TOKEN = re.compile(
    r"\s*(\(|\)|\bAND\b|\bOR\b|\bWITH\b|[A-Za-z0-9.\-+]+)", re.IGNORECASE
)


class _SpdxSyntaxError(Exception):
    """表达式不合法（括号不配对、悬空运算符等）。"""


def _spdx_tokens(text: str) -> list[str]:
    """把表达式切成 token 序列。遇到无法识别的字符返回空列表。"""
    tokens: list[str] = []
    position = 0
    while position < len(text):
        match = _SPDX_TOKEN.match(text, position)
        if match is None:
            # 剩余部分不是合法 token（空白除外）——整体判非法。
            return [] if text[position:].strip() else tokens
        tokens.append(match.group(1))
        position = match.end()
    return tokens


class _SpdxParser:
    """递归下降解析器：`or := and (OR and)*`、`and := term (AND term)*`。

    **不做短路求值**：`AND` 的左侧为假时仍要消费右侧的 token，否则
    `GPL-3.0-only AND (MIT` 这种括号不配对的表达式会因为右侧没解析而漏判
    语法错误。许可门禁要的是「整条表达式合法且满足」，不是「能证明为真」。
    """

    def __init__(self, tokens: list[str], allowed: frozenset[str]) -> None:
        self._tokens = tokens
        self._allowed = allowed
        self._pos = 0

    def at_end(self) -> bool:
        return self._pos >= len(self._tokens)

    def _peek(self) -> str | None:
        return self._tokens[self._pos] if self._pos < len(self._tokens) else None

    def parse_or(self) -> bool:
        value = self.parse_and()
        while self._peek() is not None and self._peek().upper() == "OR":  # type: ignore[union-attr]
            self._pos += 1
            value = self.parse_and() or value
        return value

    def parse_and(self) -> bool:
        value = self.parse_term()
        while self._peek() is not None and self._peek().upper() == "AND":  # type: ignore[union-attr]
            self._pos += 1
            value = self.parse_term() and value
        return value

    def parse_term(self) -> bool:
        token = self._peek()
        if token is None:
            raise _SpdxSyntaxError("表达式在需要操作数处结束")
        if token == "(":
            self._pos += 1
            value = self.parse_or()
            if self._peek() != ")":
                raise _SpdxSyntaxError("括号不配对")
            self._pos += 1
            return value
        if token == ")" or token.upper() in {"AND", "OR", "WITH"}:
            raise _SpdxSyntaxError(f"需要许可 id，却遇到 {token!r}")
        self._pos += 1
        # `WITH` 例外当整体：拼成 `base WITH exception` 再查白名单。
        if self._peek() is not None and self._peek().upper() == "WITH":  # type: ignore[union-attr]
            self._pos += 1
            exception = self._peek()
            if exception is None or exception in {"(", ")"}:
                raise _SpdxSyntaxError("WITH 后缺例外 id")
            self._pos += 1
            token = f"{token} WITH {exception}"
        return token in self._allowed


def spdx_atoms(expression: str) -> frozenset[str]:
    """表达式里的原子许可 id（`WITH` 组合当一个原子）。

    `sbom.py` 的许可漂移检测用它：把登记的表达式拆成原子集合，看 SBOM 声明的
    许可是否落在集合里。**畸形表达式返回空集**——空集会让漂移检查判为不匹配，
    也就是报出来，这是保守方向。

    改动前用 `re.split` 按 `OR`/`AND` 切，括号会留在 atom 里
    （`(MIT` ≠ `MIT`），带括号的登记表达式一律对不上。
    """
    tokens = _spdx_tokens(expression.strip())
    if not tokens:
        return frozenset()
    atoms: set[str] = set()
    pending_with = False
    for token in tokens:
        upper = token.upper()
        if token in {"(", ")"}:
            pending_with = False
            continue
        if upper in {"AND", "OR"}:
            pending_with = False
            continue
        if upper == "WITH":
            pending_with = True
            continue
        if pending_with and atoms:
            # 与上一个原子拼成 `base WITH exception`。
            previous = atoms.pop()
            atoms.add(f"{previous} WITH {token}")
            pending_with = False
            continue
        atoms.add(token)
        pending_with = False
    return frozenset(atoms)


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
