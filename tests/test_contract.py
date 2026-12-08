"""契约冻结与 diff 门禁（ADR-011 决策 1）。

M4 验收：门禁能拦住 major 改动。判级用最小 spec 逐条断言，基线本身另有一条
测试保证「冻结后没漂」。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

from pumice.contract import BASELINE, diff, render

BASE = {
    "openapi": "3.1.0",
    "paths": {
        "/v1/jobs": {
            "post": {
                "parameters": [
                    {
                        "name": "Idempotency-Key",
                        "in": "header",
                        "required": False,
                        "schema": {"type": "string"},
                    }
                ],
                "requestBody": {
                    "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Job"}}}
                },
                "responses": {
                    "202": {
                        "headers": {"Operation-Location": {"schema": {"type": "string"}}},
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/Job"}
                            }
                        },
                    },
                    "401": {"content": {"application/json": {"schema": {}}}},
                },
            }
        }
    },
    "components": {
        "schemas": {
            "Job": {
                "type": "object",
                "required": ["jobId", "status"],
                "properties": {
                    "jobId": {"type": "string"},
                    "status": {"type": "string", "enum": ["running", "succeeded", "failed"]},
                },
            }
        },
        "securitySchemes": {"ApiKey": {"type": "apiKey", "in": "header", "name": "X-Pumice-Api-Key"}},
    },
}


def _levels(baseline: dict, current: dict) -> set[str]:
    return {change.level for change in diff(baseline, current)}


def _with(mutate) -> dict:
    current = copy.deepcopy(BASE)
    mutate(current)
    return current


def test_identical_spec_has_no_changes():
    assert diff(BASE, copy.deepcopy(BASE)) == []


def test_removing_a_path_is_major():
    def drop(spec):
        del spec["paths"]["/v1/jobs"]

    assert _levels(BASE, _with(drop)) == {"major"}


def test_removing_a_method_is_major():
    def drop(spec):
        del spec["paths"]["/v1/jobs"]["post"]

    assert _levels(BASE, _with(drop)) == {"major"}


def test_removing_a_field_is_major():
    def drop(spec):
        del spec["components"]["schemas"]["Job"]["properties"]["jobId"]

    assert _levels(BASE, _with(drop)) == {"major"}


def test_making_an_optional_field_required_is_major():
    def tighten(spec):
        spec["components"]["schemas"]["Job"]["required"].append("warnings")

    assert _levels(BASE, _with(tighten)) == {"major"}


def test_making_an_optional_parameter_required_is_major():
    def tighten(spec):
        spec["paths"]["/v1/jobs"]["post"]["parameters"][0]["required"] = True

    assert _levels(BASE, _with(tighten)) == {"major"}


def test_narrowing_a_type_is_major():
    def narrow(spec):
        spec["components"]["schemas"]["Job"]["properties"]["jobId"]["type"] = "integer"

    assert _levels(BASE, _with(narrow)) == {"major"}


def test_removing_an_enum_value_is_major():
    def drop(spec):
        spec["components"]["schemas"]["Job"]["properties"]["status"]["enum"].remove("failed")

    assert _levels(BASE, _with(drop)) == {"major"}


def test_removing_a_response_status_is_major():
    def drop(spec):
        del spec["paths"]["/v1/jobs"]["post"]["responses"]["401"]

    assert _levels(BASE, _with(drop)) == {"major"}


def test_removing_a_response_header_is_major():
    def drop(spec):
        del spec["paths"]["/v1/jobs"]["post"]["responses"]["202"]["headers"]

    assert _levels(BASE, _with(drop)) == {"major"}


def test_removing_a_model_is_major():
    def drop(spec):
        del spec["components"]["schemas"]["Job"]

    assert _levels(BASE, _with(drop)) == {"major"}


def test_removing_a_security_scheme_is_major():
    def drop(spec):
        del spec["components"]["securitySchemes"]["ApiKey"]

    assert _levels(BASE, _with(drop)) == {"major"}


def test_removing_a_request_media_type_is_major():
    def drop(spec):
        del spec["paths"]["/v1/jobs"]["post"]["requestBody"]["content"]["application/json"]

    assert _levels(BASE, _with(drop)) == {"major"}


def test_adding_a_path_is_minor():
    def add(spec):
        spec["paths"]["/v1/jobs/{job_id}"] = {"get": {"responses": {}}}

    assert _levels(BASE, _with(add)) == {"minor"}


def test_adding_an_optional_field_is_minor():
    def add(spec):
        spec["components"]["schemas"]["Job"]["properties"]["warnings"] = {"type": "array"}

    assert _levels(BASE, _with(add)) == {"minor"}


def test_adding_an_enum_value_is_minor():
    def add(spec):
        spec["components"]["schemas"]["Job"]["properties"]["status"]["enum"].append("canceled")

    assert _levels(BASE, _with(add)) == {"minor"}


def test_adding_an_optional_parameter_is_minor():
    def add(spec):
        spec["paths"]["/v1/jobs"]["post"]["parameters"].append(
            {"name": "dryRun", "in": "query", "required": False, "schema": {"type": "boolean"}}
        )

    assert _levels(BASE, _with(add)) == {"minor"}


def test_adding_a_required_parameter_is_major():
    def add(spec):
        spec["paths"]["/v1/jobs"]["post"]["parameters"].append(
            {"name": "tenant", "in": "query", "required": True, "schema": {"type": "string"}}
        )

    assert _levels(BASE, _with(add)) == {"major"}


def test_relaxing_a_required_field_is_minor():
    def relax(spec):
        spec["components"]["schemas"]["Job"]["required"].remove("status")

    assert _levels(BASE, _with(relax)) == {"minor"}


def test_description_only_change_is_not_reported():
    """纯文字改动不判级——否则基线会逼着人每次都 freeze。"""

    def reword(spec):
        spec["components"]["schemas"]["Job"]["description"] = "换个说法"
        spec["paths"]["/v1/jobs"]["post"]["summary"] = "提交任务"

    assert diff(BASE, _with(reword)) == []


def test_render_marks_major_with_cross():
    def drop(spec):
        del spec["paths"]["/v1/jobs"]

    text = render(diff(BASE, _with(drop)))

    assert "✗ [major]" in text
    assert "路径被删除" in text


def test_frozen_baseline_matches_the_served_contract():
    """基线与当前 OpenAPI 必须一致，否则门禁本身就是假的。"""
    from pumice.contract import build_spec

    baseline = json.loads(Path(BASELINE).read_text(encoding="utf-8"))

    assert diff(baseline, build_spec()) == []
