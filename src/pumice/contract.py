"""OpenAPI 契约冻结与 diff 门禁（ADR-011 §五 决策 1）。

`freeze` 把当前 OpenAPI 落成基线；`check` 比对基线与现状并判级：

- **major**（破坏性）：删路径/方法、删必填字段、字段类型变窄、新增必填参数、
  删枚举值、响应状态码消失——客户代码会直接崩。
- **minor**（新增）：加路径、加可选字段、加枚举值、放宽约束——客户不受影响。
- **patch**：描述、示例、标题这类纯文字。

major 必须显式放行（`--allow major`），否则退出码 1。minor/patch 不拦，
但要打印出来让人知道契约面在长。

只比对外契约面：`/metrics` 与内部端点不入 schema（`include_in_schema=False`），
基线里本来就没有，diff 也不会看到它们。
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

BASELINE = Path("config/openapi-baseline.json")
METHODS = ("get", "put", "post", "delete", "patch", "head", "options")


@dataclass(frozen=True)
class Change:
    level: str
    where: str
    what: str


def build_spec() -> dict[str, Any]:
    """从当前代码生成 OpenAPI。延迟导入，让本模块在无运行期依赖时也能被测试引用。"""
    from pumice.service.app import create_app

    return create_app().openapi()


def diff(baseline: dict[str, Any], current: dict[str, Any]) -> list[Change]:
    changes: list[Change] = []
    _diff_paths(baseline, current, changes)
    _diff_components(baseline, current, changes)
    _diff_security(baseline, current, changes)
    return changes


def _diff_paths(
    baseline: dict[str, Any], current: dict[str, Any], changes: list[Change]
) -> None:
    old_paths = baseline.get("paths") or {}
    new_paths = current.get("paths") or {}
    for path, old_ops in old_paths.items():
        new_ops = new_paths.get(path)
        if new_ops is None:
            changes.append(Change("major", path, "路径被删除"))
            continue
        for method, old_op in old_ops.items():
            if method not in METHODS:
                continue
            new_op = new_ops.get(method)
            where = f"{method.upper()} {path}"
            if new_op is None:
                changes.append(Change("major", where, "方法被删除"))
                continue
            _diff_operation(where, old_op, new_op, changes)
    for path in new_paths:
        if path not in old_paths:
            changes.append(Change("minor", path, "新增路径"))
        else:
            for method in new_paths[path]:
                if method in METHODS and method not in old_paths[path]:
                    changes.append(
                        Change("minor", f"{method.upper()} {path}", "新增方法")
                    )


def _diff_operation(
    where: str, old_op: dict[str, Any], new_op: dict[str, Any], changes: list[Change]
) -> None:
    old_params = _params(old_op)
    new_params = _params(new_op)
    for key, old_param in old_params.items():
        new_param = new_params.get(key)
        if new_param is None:
            changes.append(Change("major", where, f"参数 {key} 被删除"))
            continue
        if not old_param.get("required") and new_param.get("required"):
            changes.append(Change("major", where, f"可选参数 {key} 变成必填"))
    for key, new_param in new_params.items():
        if key not in old_params:
            level = "major" if new_param.get("required") else "minor"
            changes.append(
                Change(level, where, f"{'新增必填' if level == 'major' else '新增可选'}参数 {key}")
            )

    old_responses = set(old_op.get("responses") or {})
    new_responses = set(new_op.get("responses") or {})
    for status in sorted(old_responses - new_responses):
        changes.append(Change("major", where, f"响应状态码 {status} 被删除"))
    for status in sorted(new_responses - old_responses):
        changes.append(Change("minor", where, f"新增响应状态码 {status}"))

    old_body = _request_body(old_op)
    new_body = _request_body(new_op)
    if old_body and not new_body:
        changes.append(Change("major", where, "请求体被删除"))
    elif old_body and new_body:
        _diff_content(f"{where} 请求体", old_body, new_body, changes)

    for status in sorted(old_responses & new_responses):
        old_resp = old_op["responses"][status]
        new_resp = new_op["responses"][status]
        _diff_content(
            f"{where} {status}",
            old_resp.get("content") or {},
            new_resp.get("content") or {},
            changes,
        )
        _diff_headers(f"{where} {status}", old_resp, new_resp, changes)


def _diff_content(
    where: str,
    old_content: dict[str, Any],
    new_content: dict[str, Any],
    changes: list[Change],
) -> None:
    for media, old_media in old_content.items():
        new_media = new_content.get(media)
        if new_media is None:
            changes.append(Change("major", where, f"媒体类型 {media} 被删除"))
            continue
        old_schema = old_media.get("schema") or {}
        new_schema = new_media.get("schema") or {}
        _diff_schema(f"{where} {media}", old_schema, new_schema, changes, set())
    for media in new_content:
        if media not in old_content:
            changes.append(Change("minor", where, f"新增媒体类型 {media}"))


def _diff_headers(
    where: str, old_resp: dict[str, Any], new_resp: dict[str, Any], changes: list[Change]
) -> None:
    old_headers = old_resp.get("headers") or {}
    new_headers = new_resp.get("headers") or {}
    for name in old_headers:
        if name not in new_headers:
            changes.append(Change("major", where, f"响应头 {name} 被删除"))
    for name in new_headers:
        if name not in old_headers:
            changes.append(Change("minor", where, f"新增响应头 {name}"))


def _diff_schema(
    where: str,
    old: dict[str, Any],
    new: dict[str, Any],
    changes: list[Change],
    seen: set[str],
) -> None:
    """比对两份 schema 节点。递归只在两侧都有内联内容时下钻。"""
    old_ref = old.get("$ref")
    new_ref = new.get("$ref")
    if old_ref or new_ref:
        if old_ref != new_ref:
            changes.append(Change("major", where, f"$ref 从 {old_ref} 变成 {new_ref}"))
        return
    key = where
    if key in seen:
        return
    seen.add(key)

    old_type = old.get("type")
    new_type = new.get("type")
    if old_type != new_type:
        changes.append(Change("major", where, f"类型从 {old_type} 变成 {new_type}"))
        return

    _diff_enum(where, old, new, changes)
    _diff_required(where, old, new, changes)
    _diff_variants(where, old, new, changes, seen)

    old_props = old.get("properties") or {}
    new_props = new.get("properties") or {}
    for name in old_props:
        if name not in new_props:
            changes.append(Change("major", where, f"字段 {name} 被删除"))
        else:
            _diff_schema(f"{where}.{name}", old_props[name], new_props[name], changes, seen)
    for name in new_props:
        if name not in old_props:
            changes.append(Change("minor", where, f"新增字段 {name}"))

    if "items" in old and "items" in new:
        _diff_schema(f"{where}[]", old["items"], new["items"], changes, seen)


def _diff_variants(
    where: str,
    old: dict[str, Any],
    new: dict[str, Any],
    changes: list[Change],
    seen: set[str],
) -> None:
    """比对 `anyOf` / `oneOf` 的分支。

    **不下钻就会漏检 major 变更**：Pydantic 把 `Literal["a", "b"] | None` 序列化成
    `anyOf: [{enum: [...]}, {type: "null"}]`，单值 `Literal["utf16"] | None` 则是
    `anyOf: [{const: "utf16"}, {type: "null"}]`。两侧都有 `anyOf` 时如果只比外层
    （都没有 `type` / `enum` / `properties`），枚举值被删光也报不出来。

    分支按 `type` 配对（`null` 对 `null`、字符串对字符串），配不上的算删/增。
    """
    for keyword in ("anyOf", "oneOf"):
        old_branches = old.get(keyword)
        new_branches = new.get(keyword)
        if not isinstance(old_branches, list) or not isinstance(new_branches, list):
            continue
        old_by_type = _branches_by_type(old_branches)
        new_by_type = _branches_by_type(new_branches)
        for key, old_branch in old_by_type.items():
            new_branch = new_by_type.get(key)
            if new_branch is None:
                changes.append(
                    Change("major", f"{where}.{keyword}", f"分支 {key} 被删除")
                )
                continue
            _diff_schema(f"{where}.{keyword}[{key}]", old_branch, new_branch, changes, seen)
        for key in new_by_type:
            if key not in old_by_type:
                changes.append(Change("minor", f"{where}.{keyword}", f"新增分支 {key}"))


def _branches_by_type(branches: list[Any]) -> dict[str, dict[str, Any]]:
    """按 `type` 给分支分组；同 type 多个时只留第一个（保守：宁可少报不误报）。"""
    grouped: dict[str, dict[str, Any]] = {}
    for index, branch in enumerate(branches):
        if not isinstance(branch, dict):
            continue
        key = str(branch.get("type") or f"#{index}")
        grouped.setdefault(key, branch)
    return grouped


def _enum_values(schema: dict[str, Any]) -> list[Any] | None:
    """取枚举值列表；`const` 视为单值枚举。

    OpenAPI 3.1 / JSON Schema 2020-12 用 `const` 表达单值，Pydantic 对
    `Literal["utf16"]` 就走这条路——不认它就会把「单值被删」当成无变更。
    """
    enum = schema.get("enum")
    if isinstance(enum, list):
        return enum
    if "const" in schema:
        return [schema["const"]]
    return None


def _diff_enum(
    where: str, old: dict[str, Any], new: dict[str, Any], changes: list[Change]
) -> None:
    old_enum = _enum_values(old)
    new_enum = _enum_values(new)
    if old_enum is None or new_enum is None:
        if old_enum is None and new_enum is not None:
            changes.append(Change("major", where, "自由值被收紧成枚举"))
        return
    for value in old_enum:
        if value not in new_enum:
            changes.append(Change("major", where, f"枚举值 {value!r} 被删除"))
    for value in new_enum:
        if value not in old_enum:
            changes.append(Change("minor", where, f"新增枚举值 {value!r}"))


def _diff_required(
    where: str, old: dict[str, Any], new: dict[str, Any], changes: list[Change]
) -> None:
    old_required = set(old.get("required") or [])
    new_required = set(new.get("required") or [])
    for name in sorted(new_required - old_required):
        changes.append(Change("major", where, f"字段 {name} 变成必填"))
    for name in sorted(old_required - new_required):
        changes.append(Change("minor", where, f"字段 {name} 变成可选"))


def _diff_components(
    baseline: dict[str, Any], current: dict[str, Any], changes: list[Change]
) -> None:
    old_schemas = (baseline.get("components") or {}).get("schemas") or {}
    new_schemas = (current.get("components") or {}).get("schemas") or {}
    for name, old_schema in old_schemas.items():
        new_schema = new_schemas.get(name)
        if new_schema is None:
            changes.append(Change("major", f"components.schemas.{name}", "模型被删除"))
            continue
        _diff_schema(f"components.schemas.{name}", old_schema, new_schema, changes, set())
    for name in new_schemas:
        if name not in old_schemas:
            changes.append(Change("minor", f"components.schemas.{name}", "新增模型"))


def _diff_security(
    baseline: dict[str, Any], current: dict[str, Any], changes: list[Change]
) -> None:
    old_schemes = (baseline.get("components") or {}).get("securitySchemes") or {}
    new_schemes = (current.get("components") or {}).get("securitySchemes") or {}
    for name in old_schemes:
        if name not in new_schemes:
            changes.append(Change("major", f"securitySchemes.{name}", "认证方案被删除"))
    for name in new_schemes:
        if name not in old_schemes:
            changes.append(Change("minor", f"securitySchemes.{name}", "新增认证方案"))


def _params(operation: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        f"{item.get('in')}:{item.get('name')}": item
        for item in operation.get("parameters") or []
    }


def _request_body(operation: dict[str, Any]) -> dict[str, Any]:
    body = operation.get("requestBody")
    return (body or {}).get("content") or {}


def render(changes: list[Change]) -> str:
    if not changes:
        return "契约与基线一致"
    lines = [
        f"{'✗' if change.level == 'major' else '·'} [{change.level}] {change.where}: {change.what}"
        for change in sorted(changes, key=lambda c: (c.level != "major", c.where))
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pumice-contract", description="OpenAPI 契约冻结与 diff 门禁"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("freeze", help="把当前 OpenAPI 写成基线")
    check = commands.add_parser("check", help="比对基线与当前 OpenAPI")
    check.add_argument("--baseline", default=str(BASELINE))
    check.add_argument(
        "--allow",
        choices=("major", "minor"),
        help="放行该级别及以下的改动；major 必须显式给",
    )
    args = parser.parse_args(argv)

    spec = build_spec()
    if args.command == "freeze":
        Path(BASELINE).write_text(
            json.dumps(spec, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(f"基线已写入 {BASELINE}")
        return 0

    baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
    changes = diff(baseline, spec)
    print(render(changes))
    levels = {change.level for change in changes}
    if "major" in levels and args.allow != "major":
        print(
            "\n破坏性改动：先确认客户侧有迁移路径，再用 --allow major 放行并更新基线",
            file=sys.stderr,
        )
        return 1
    if "minor" in levels and args.allow is None:
        print("\n契约面有新增（非破坏）：跑 freeze 更新基线即可")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
