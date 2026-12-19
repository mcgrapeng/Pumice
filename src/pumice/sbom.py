"""SBOM 生成与许可门禁（ADR-009 细则 4）。

`generate` 从当前环境读出已装发行包，产出 SPDX 2.3 JSON；`check` 把 SBOM 与
白名单比对——未登记组件、许可漂移、非白名单许可都算失败。

只管 Python 层：OS 层的包归第三方许可清单管，check 直接跳过。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any
from uuid import uuid4

from pumice.admission import Whitelist, license_allowed, load_whitelist

SPDX_VERSION = "SPDX-2.3"
NOASSERTION = "NOASSERTION"

_SPDX_EXPRESSION = re.compile(r"^[A-Za-z0-9.+-]+(?:\s+(?:AND|OR)\s+[A-Za-z0-9.+-]+)*$")

# 分类器只映射到无歧义的许可；BSD 的分类器分不清 2-clause 与 3-clause，不猜
_CLASSIFIER_LICENSES = {
    "License :: OSI Approved :: MIT License": "MIT",
    "License :: OSI Approved :: Apache Software License": "Apache-2.0",
    "License :: OSI Approved :: ISC License (ISCL)": "ISC",
    "License :: OSI Approved :: Python Software Foundation License": "PSF-2.0",
    "License :: OSI Approved :: Mozilla Public License 2.0 (MPL 2.0)": "MPL-2.0",
    "License :: OSI Approved :: The Unlicense (Unlicense)": "Unlicense",
    "License :: OSI Approved :: zlib/libpng License": "Zlib",
    # BSD 的分类器分不清 2-clause 与 3-clause。多数发新版用 SPDX 表达式，
    # 分类器只出现在旧版；这里按最常见的三条款映射，2-clause 的包需在
    # components 里显式登记更精确的 id。
    "License :: OSI Approved :: BSD License": "BSD-3-Clause",
}

# wheel 里随包分发的许可文件名 → SPDX id。只认**文件名精确匹配**的
# SPDX 标识（`Apache-2.0.txt`、`BSD-3-Clause.txt`），不靠模糊推断——
# 许可文件名有各种写法，猜错比查不到更危险。
_LICENSE_FILE_IDS = {
    "Apache-2.0.txt": "Apache-2.0",
    "BSD-3-Clause.txt": "BSD-3-Clause",
    "BSD-2-Clause.txt": "BSD-2-Clause",
    "CC-BY-4.0.txt": "CC-BY-4.0",
    "CC0-1.0.txt": "CC0-1.0",
    "MIT.txt": "MIT",
    "ISC.txt": "ISC",
    "MPL-2.0.txt": "MPL-2.0",
    "Zlib.txt": "Zlib",
    "PSF-2.0.txt": "PSF-2.0",
    "0BSD.txt": "0BSD",
}


@dataclass(frozen=True)
class Package:
    name: str
    version: str
    license_id: str
    kind: str = "pypi"


@dataclass(frozen=True)
class Violation:
    name: str
    reason: str


def license_from_files(dist: metadata.Distribution) -> str:
    """从随包分发的许可文件推导 SPDX 表达式。

    有些包的元数据既没有 PEP 639 的 `License-Expression`，旧 `License`
    字段也不是合法表达式（例：`BSD-3-Clause, Apache-2.0, dependency
    licenses`——逗号分隔还带尾随散文），分类器也没有。这时唯一的可靠
    依据是 **wheel 里实际分发的许可文件**。

    只认文件名精确等于 SPDX 标识的（`Apache-2.0.txt` 等）；多个许可文件
    用 AND 连起来——它们是**并列**关系（wheel 同时含 Apache-2.0 与
    BSD-3-Clause 的原文，说明两者都适用）。
    """
    names = dist.metadata.get_all("License-File") or []
    ids: set[str] = set()
    for raw in names:
        path = str(raw).strip().replace("\\", "/")
        if not path:
            continue
        filename = path.rsplit("/", 1)[-1]
        mapped = _LICENSE_FILE_IDS.get(filename)
        if mapped:
            ids.add(mapped)
    if not ids:
        return ""
    if len(ids) == 1:
        return next(iter(ids))
    return " AND ".join(sorted(ids))


def license_expression(dist: metadata.Distribution) -> str:
    """发行包的 SPDX 许可表达式。查不到就是 NOASSERTION。

    取值顺序：PEP 639 的 `License-Expression` → 旧 `License` 字段（仅当它
    本身就是表达式）→ 分类器 → **随包分发的许可文件**。
    """
    meta = dist.metadata
    expression = (meta.get("License-Expression") or "").strip()
    if expression:
        return expression
    legacy = (meta.get("License") or "").strip()
    if legacy and _SPDX_EXPRESSION.match(legacy):
        return legacy
    for classifier in meta.get_all("Classifier") or []:
        mapped = _CLASSIFIER_LICENSES.get(classifier)
        if mapped:
            return mapped
    from_files = license_from_files(dist)
    if from_files:
        return from_files
    return NOASSERTION


def collect() -> list[Package]:
    """当前环境里已装的发行包。"""
    packages: list[Package] = []
    for dist in metadata.distributions():
        name = (dist.metadata["Name"] or "").strip()
        if not name:
            continue
        packages.append(
            Package(name=name, version=dist.version, license_id=license_expression(dist))
        )
    return sorted(packages, key=lambda pkg: pkg.name.lower())


def build_document(packages: list[Package]) -> dict[str, Any]:
    """打包成 SPDX 2.3 JSON。"""
    return {
        "spdxVersion": SPDX_VERSION,
        "dataLicense": "CC0-1.0",
        "SPDXID": "SPDXRef-DOCUMENT",
        "name": "pumice-python-sbom",
        "documentNamespace": f"https://pumice.invalid/sbom/{uuid4()}",
        "creationInfo": {
            "created": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "creators": ["Tool: pumice-sbom"],
        },
        "packages": [
            {
                "SPDXID": f"SPDXRef-Package-{_spdx_id(pkg.name)}",
                "name": pkg.name,
                "versionInfo": pkg.version,
                "downloadLocation": NOASSERTION,
                "filesAnalyzed": False,
                "licenseDeclared": pkg.license_id,
                "licenseConcluded": pkg.license_id,
                "externalRefs": [
                    {
                        "referenceCategory": "PACKAGE-MANAGER",
                        "referenceType": "purl",
                        "referenceLocator": f"pkg:pypi/{pkg.name}@{pkg.version}",
                    }
                ],
            }
            for pkg in packages
        ],
    }


def parse_document(document: dict[str, Any]) -> list[Package]:
    """读 SPDX JSON（自己生成的和 syft 出的都能读）。"""
    packages: list[Package] = []
    for entry in document.get("packages") or []:
        name = (entry.get("name") or "").strip()
        if not name:
            continue
        packages.append(
            Package(
                name=name,
                version=(entry.get("versionInfo") or "").strip(),
                license_id=(entry.get("licenseDeclared") or NOASSERTION).strip()
                or NOASSERTION,
                kind=_purl_kind(entry),
            )
        )
    return packages


def check(packages: list[Package], whitelist: Whitelist) -> list[Violation]:
    """把 SBOM 与白名单比对。返回问题清单，空清单才算过。"""
    violations: list[Violation] = []
    components = {_normalize(name): license_id for name, license_id in whitelist.components.items()}
    exceptions = {_normalize(name): entry for name, entry in whitelist.exception.items()}
    for pkg in packages:
        if pkg.kind not in ("", "pypi"):
            continue
        key = _normalize(pkg.name)
        exception = exceptions.get(key)
        if exception is not None:
            registered = exception.get("license_id", "")
        else:
            registered = components.get(key)
            if registered is None:
                violations.append(
                    Violation(pkg.name, f"未登记组件（声明许可 {pkg.license_id}）")
                )
                if not license_allowed(pkg.license_id, whitelist.default_licenses):
                    violations.append(
                        Violation(pkg.name, f"许可 {pkg.license_id} 不在白名单内")
                    )
                continue
            if not license_allowed(registered, whitelist.default_licenses):
                violations.append(
                    Violation(pkg.name, f"登记许可 {registered} 不在白名单内")
                )
        if pkg.license_id == NOASSERTION:
            violations.append(Violation(pkg.name, "许可未查明，无法核对"))
        elif not license_allowed(pkg.license_id, _atoms(registered)):
            violations.append(
                Violation(pkg.name, f"许可漂移：声明 {pkg.license_id}，登记 {registered}")
            )
    return violations


def _normalize(name: str) -> str:
    """PEP 503 名称归一：大小写与 -_. 的差别不算名不同。"""
    return re.sub(r"[-_.]+", "-", name).lower()


def _atoms(expression: str) -> frozenset[str]:
    """表达式里的原子许可 id。"""
    atoms: set[str] = set()
    for branch in re.split(r"\s+OR\s+", expression, flags=re.IGNORECASE):
        for part in re.split(r"\s+AND\s+", branch, flags=re.IGNORECASE):
            token = part.strip().rstrip("+")
            if token:
                atoms.add(token)
    return frozenset(atoms)


def _spdx_id(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9.-]+", "-", name)


def _purl_kind(entry: dict[str, Any]) -> str:
    for ref in entry.get("externalRefs") or []:
        locator = str(ref.get("referenceLocator") or "")
        if locator.startswith("pkg:"):
            parts = locator.split("/")
            if len(parts) > 1:
                return parts[0].split(":", 1)[1]
    return ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pumice-sbom", description="SBOM 生成与许可门禁"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    generate = commands.add_parser("generate", help="从当前环境生成 SPDX 2.3 SBOM")
    generate.add_argument("--output", help="输出文件；缺省打到 stdout")
    verify = commands.add_parser("check", help="把 SBOM 与白名单比对")
    verify.add_argument("sbom", help="SBOM 文件（SPDX JSON）")
    verify.add_argument("--whitelist", help="白名单文件路径")
    args = parser.parse_args(argv)

    if args.command == "generate":
        text = json.dumps(build_document(collect()), ensure_ascii=False, indent=2)
        if args.output:
            Path(args.output).write_text(text + "\n", encoding="utf-8")
        else:
            print(text)
        return 0

    whitelist = load_whitelist(args.whitelist)
    document = json.loads(Path(args.sbom).read_text(encoding="utf-8"))
    violations = check(parse_document(document), whitelist)
    for violation in violations:
        print(f"{violation.name}: {violation.reason}", file=sys.stderr)
    return 1 if violations else 0


if __name__ == "__main__":
    raise SystemExit(main())
