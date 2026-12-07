"""SBOM 与许可门禁（ADR-009 细则 4）。"""

from __future__ import annotations

import json

from pumice.admission import license_allowed, load_whitelist
from pumice.sbom import (
    NOASSERTION,
    Package,
    build_document,
    check,
    collect,
    license_expression,
    parse_document,
)


class _Meta(dict):
    """够用的发行包元数据替身。"""

    def __init__(self, data: dict[str, str], classifiers: tuple[str, ...] = ()) -> None:
        super().__init__(data)
        self._classifiers = list(classifiers)

    def get_all(self, name: str, failobj=None):
        if name == "Classifier":
            return self._classifiers
        return failobj


class _Dist:
    def __init__(self, meta: _Meta) -> None:
        self.metadata = meta


def test_agpl_dependency_is_blocked():
    """M3 验收：声明 AGPL-3.0 的依赖被白名单门禁拦下。"""
    packages = [Package(name="agpl-demo", version="1.0", license_id="AGPL-3.0")]

    violations = check(packages, load_whitelist())

    reasons = " ".join(v.reason for v in violations)
    assert "未登记组件" in reasons
    assert "AGPL-3.0 不在白名单内" in reasons


def test_unregistered_package_is_blocked():
    packages = [Package(name="mystery-lib", version="1.0", license_id="MIT")]

    violations = check(packages, load_whitelist())

    assert any("未登记组件" in v.reason for v in violations)


def test_license_drift_is_blocked():
    """白名单登记 MIT，实际装的是 GPL——漂移要报出来。"""
    packages = [Package(name="fastapi", version="0.135.4", license_id="GPL-3.0-only")]

    violations = check(packages, load_whitelist())

    assert any("许可漂移" in v.reason for v in violations)


def test_registered_permissive_package_passes():
    packages = [Package(name="fastapi", version="0.135.4", license_id="MIT")]

    assert check(packages, load_whitelist()) == []


def test_name_normalization_matches_different_spellings():
    """发行包名的大小写与 -_. 差别不算名不同（PEP 503）。"""
    packages = [
        Package(name="pydantic_core", version="2.0", license_id="MIT"),
        Package(name="PyJWT", version="2.0", license_id="MIT"),
    ]

    assert check(packages, load_whitelist()) == []


def test_whitelist_components_are_permissive():
    """白名单本身不能藏着 copyleft 许可。"""
    whitelist = load_whitelist()

    for name, license_id in whitelist.components.items():
        assert license_allowed(license_id, whitelist.default_licenses), (
            f"{name} 的许可 {license_id} 不在白名单内"
        )


def test_os_packages_are_skipped():
    """OS 层的包归第三方许可清单管，不进这道门禁。"""
    document = {
        "packages": [
            {
                "name": "libc6",
                "versionInfo": "2.36",
                "licenseDeclared": "GPL-2.0-only",
                "externalRefs": [
                    {
                        "referenceCategory": "PACKAGE-MANAGER",
                        "referenceType": "purl",
                        "referenceLocator": "pkg:deb/debian/libc6@2.36",
                    }
                ],
            }
        ]
    }

    assert check(parse_document(document), load_whitelist()) == []


def test_sbom_roundtrip():
    document = build_document(collect())

    assert document["spdxVersion"] == "SPDX-2.3"
    packages = parse_document(document)
    assert packages, "本机装了不少包，SBOM 不该是空的"
    assert all(pkg.kind == "pypi" for pkg in packages)
    assert {pkg.name for pkg in packages} >= {"fastapi", "starlette"}


def test_generated_document_is_valid_json():
    document = build_document(collect())

    assert json.loads(json.dumps(document))["packages"]


def test_license_expression_reads_pep639_field():
    dist = _Dist(_Meta({"License-Expression": "MIT", "License": "全文不该被采信"}))

    assert license_expression(dist) == "MIT"


def test_license_expression_falls_back_to_classifier():
    dist = _Dist(
        _Meta({}, ("License :: OSI Approved :: MIT License", "Programming Language :: Python"))
    )

    assert license_expression(dist) == "MIT"


def test_unknown_license_is_noassertion():
    dist = _Dist(_Meta({"License": "这里是许可证全文\n第二行"}))

    assert license_expression(dist) == NOASSERTION
