"""XLSX 精细层：直接读 OOXML 部件，避免 openpyxl 幽灵宽物化。

覆盖：工作簿 sheet 部件映射、声明维度上限（NFR-LIM-4）、公式、批注、
超链接、定义名称、数据验证、条件格式、数字格式与图表缓存。所有 XML
走 `common.parse_xml_bytes`（禁实体/网络），单部件有大小上限。
"""

from __future__ import annotations

from pathlib import PurePosixPath
import re
import zipfile
from typing import Any

from pumice.errors import ParseError
from pumice.plugins.common import parse_xml_bytes, read_xml_part, sanitize_url

MAX_DECLARED_CELLS = 10_000_000
MAX_FORMULA_CELLS = 50_000
MAX_COMMENTS = 5_000
MAX_HYPERLINKS = 5_000
MAX_STYLED_CELLS = 20_000
MAX_VALIDATIONS = 500
MAX_CHART_POINTS = 50_000
MAX_SHEET_XML_BYTES = 32 * 1024 * 1024

_X = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_P = "http://schemas.openxmlformats.org/package/2006/relationships"
_C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
_CP = "http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
_DC = "http://purl.org/dc/elements/1.1/"
_DCTERMS = "http://purl.org/dc/terms/"
_EP = "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"
_NS = {"x": _X, "r": _R, "p": _P, "c": _C, "cp": _CP, "dc": _DC, "dcterms": _DCTERMS, "ep": _EP}
_DIM = re.compile(rb'<dimension[^>]*\bref="([^"]+)"')
_RANGE = re.compile(r"^([A-Z]+)(\d+)(?::([A-Z]+)(\d+))?$")


def _q(tag: str) -> str:
    prefix, local = tag.split(":", 1)
    return f"{{{_NS[prefix]}}}{local}"


def _col_index(letters: str) -> int:
    value = 0
    for char in letters.upper():
        value = value * 26 + (ord(char) - 64)
    return value - 1


def _range_size(ref: str) -> tuple[int, int] | None:
    match = _RANGE.match(ref.upper())
    if not match:
        return None
    c1, r1, c2, r2 = match.groups()
    rows = (int(r2) if r2 else int(r1)) - int(r1) + 1
    cols = (_col_index(c2) if c2 else _col_index(c1)) - _col_index(c1) + 1
    if rows <= 0 or cols <= 0:
        return None
    return rows, cols


def sheet_parts(archive: zipfile.ZipFile) -> dict[str, str]:
    """sheet 名 -> 工作簿内 worksheet XML 路径。"""
    workbook = read_xml_part(archive, "xl/workbook.xml")
    rels = read_xml_part(archive, "xl/_rels/workbook.xml.rels")
    if workbook is None or rels is None:
        return {}
    targets: dict[str, str] = {}
    for rel in rels.iter(_q("p:Relationship")):
        rid = rel.get("Id", "")
        target = rel.get("Target", "")
        if rid and target:
            if target.startswith("/"):
                targets[rid] = target.lstrip("/")
            elif target.startswith("xl/"):
                targets[rid] = target
            else:
                targets[rid] = f"xl/{target}"
    mapping: dict[str, str] = {}
    for sheet in workbook.iter(_q("x:sheet")):
        name = sheet.get("name", "")
        rid = sheet.get(_q("r:id"), "")
        part = targets.get(rid)
        if name and part:
            mapping[name] = part
    return mapping


def declared_dimensions(archive: zipfile.ZipFile, part: str) -> tuple[int, int] | None:
    """工作表声明的 rows × cols；只读文件头，避免把整份 XML 拉进内存。"""
    try:
        with archive.open(part) as stream:
            head = stream.read(65536)
    except (KeyError, zipfile.BadZipFile, OSError, RuntimeError):
        return None
    match = _DIM.search(head)
    if not match:
        return None
    try:
        ref = match.group(1).decode("ascii", "ignore")
    except Exception:  # noqa: BLE001 - 非 ASCII ref 直接放弃声明检查
        return None
    return _range_size(ref)


def enforce_declared_limits(archive: zipfile.ZipFile, mapping: dict[str, str]) -> None:
    """NFR-LIM-4：声明维度超过 1000 万单元格即拒绝（幽灵宽防护）。"""
    for part in mapping.values():
        dims = declared_dimensions(archive, part)
        if dims is None:
            continue
        rows, cols = dims
        if rows * cols > MAX_DECLARED_CELLS:
            raise ParseError("too_large", "XLSX 声明维度超出上限")


def _rels_targets(archive: zipfile.ZipFile, part: str) -> dict[str, tuple[str, str]]:
    """sheet 的 rels：rid -> (type 尾部, target)。"""
    directory, filename = part.rsplit("/", 1)
    rels_name = f"{directory}/_rels/{filename}.rels"
    root = read_xml_part(archive, rels_name)
    if root is None:
        return {}
    result: dict[str, tuple[str, str]] = {}
    for rel in root.iter(_q("p:Relationship")):
        rid = rel.get("Id", "")
        target = rel.get("Target", "")
        rtype = rel.get("Type", "").rsplit("/", 1)[-1]
        if not rid or not target:
            continue
        external = rel.get("TargetMode", "") == "External"
        if external or "://" in target or target.startswith("mailto:"):
            normalized = target
        elif target.startswith("/"):
            normalized = target.lstrip("/")
        else:
            normalized = str(PurePosixPath(directory) / target)
            parts: list[str] = []
            for part in normalized.split("/"):
                if part in ("", "."):
                    continue
                if part == "..":
                    if parts:
                        parts.pop()
                    continue
                parts.append(part)
            normalized = "/".join(parts)
        result[rid] = (rtype, normalized)
    return result


def _style_formats(archive: zipfile.ZipFile) -> list[str]:
    root = read_xml_part(archive, "xl/styles.xml")
    if root is None:
        return []
    custom = {
        node.get("numFmtId", ""): node.get("formatCode", "")
        for node in root.iter(_q("x:numFmt"))
    }
    formats: list[str] = []
    cell_xfs = root.find(_q("x:cellXfs"))
    if cell_xfs is None:
        return formats
    for xf in cell_xfs.findall(_q("x:xf")):
        num_fmt_id = xf.get("numFmtId", "0")
        formats.append(custom.get(num_fmt_id, f"fmt:{num_fmt_id}"))
    return formats


def _text_nodes(node: Any) -> str:
    return "".join(t.text or "" for t in node.iter(_q("x:t"))).strip()


def parse_sheet_fine(
    archive: zipfile.ZipFile,
    part: str,
    warnings: list[str],
) -> dict[str, Any]:
    """单张表的精细字段。超限/超大时只做告警，不阻断主表格输出。"""
    try:
        info = archive.getinfo(part)
    except KeyError:
        return {}
    if info.file_size > MAX_SHEET_XML_BYTES:
        warnings.append(f"xlsx_sheet_xml_too_large:{part}")
        return {}
    try:
        root = parse_xml_bytes(archive.read(part))
    except ParseError:
        raise
    except (KeyError, zipfile.BadZipFile, OSError, RuntimeError):
        return {}

    rels = _rels_targets(archive, part)
    formulas: dict[str, str] = {}
    styled: dict[str, str] = {}
    hyperlinks: list[dict[str, str]] = []
    validations: list[dict[str, str]] = []
    conditional: list[dict[str, Any]] = []
    formulas_truncated = False
    hyperlinks_truncated = False

    style_formats = _style_formats(archive)

    for cell in root.iter(_q("x:c")):
        coord = cell.get("r", "")
        if not coord:
            continue
        f_node = cell.find(_q("x:f"))
        if f_node is not None and (f_node.text or "").strip():
            if len(formulas) < MAX_FORMULA_CELLS:
                formulas[coord] = (f_node.text or "").strip()
            else:
                formulas_truncated = True
        style_index = cell.get("s")
        if style_index is not None and len(styled) < MAX_STYLED_CELLS:
            try:
                idx = int(style_index)
            except ValueError:
                idx = -1
            if 0 <= idx < len(style_formats) and style_formats[idx] not in ("", "fmt:0"):
                styled[coord] = style_formats[idx]

    for node in root.iter(_q("x:hyperlink")):
        if len(hyperlinks) >= MAX_HYPERLINKS:
            hyperlinks_truncated = True
            break
        entry = {"ref": node.get("ref", "")}
        location = node.get("location")
        if location:
            entry["location"] = location
        rid = node.get(_q("r:id"))
        if rid:
            rtype, target = rels.get(rid, ("", ""))
            if rtype == "hyperlink" and target:
                # `target` 从关系表直读，**必须过 `sanitize_url`**——文档里的
                # `javascript:` / `vbscript:` / `data:text/html` 会原样落进
                # `extra.pumice__hyperlinks`，前端一点就执行（NFR-SEC-9）。
                # `location` 是工作簿内部锚点（`Sheet1!A1`），无 scheme 风险。
                safe = sanitize_url(target)
                if safe:
                    entry["target"] = safe
        if entry.get("ref") or entry.get("location") or entry.get("target"):
            hyperlinks.append(entry)

    for node in root.iter(_q("x:dataValidation")):
        if len(validations) >= MAX_VALIDATIONS:
            break
        entry = {
            "sqref": node.get("sqref", ""),
            "type": node.get("type", ""),
        }
        for key in ("operator", "allowBlank", "showErrorMessage"):
            value = node.get(key)
            if value is not None:
                entry[key] = value
        validations.append(entry)

    for node in root.iter(_q("x:conditionalFormatting")):
        if len(conditional) >= MAX_VALIDATIONS:
            break
        rules = node.findall(_q("x:cfRule"))
        conditional.append(
            {
                "sqref": node.get("sqref", ""),
                "rules": [rule.get("type", "") for rule in rules],
            }
        )

    comments: list[dict[str, str]] = []
    for rtype, target in rels.values():
        if rtype != "comments":
            continue
        comment_root = read_xml_part(archive, target)
        if comment_root is None:
            continue
        authors = [
            (node.text or "").strip()
            for node in comment_root.iter(_q("x:author"))
        ]
        for node in comment_root.iter(_q("x:comment")):
            if len(comments) >= MAX_COMMENTS:
                break
            author_id = node.get("authorId", "0")
            try:
                author = authors[int(author_id)]
            except (ValueError, IndexError):
                author = ""
            text_node = node.find(_q("x:text"))
            text = _text_nodes(text_node if text_node is not None else node)
            if text:
                comments.append(
                    {"ref": node.get("ref", ""), "author": author, "text": text}
                )

    return {
        "formulas": formulas,
        "formulas_truncated": formulas_truncated,
        "styled": styled,
        "hyperlinks": hyperlinks,
        "hyperlinks_truncated": hyperlinks_truncated,
        "validations": validations,
        "conditional": conditional,
        "comments": comments,
    }


def workbook_defined_names(archive: zipfile.ZipFile) -> list[dict[str, str]]:
    root = read_xml_part(archive, "xl/workbook.xml")
    if root is None:
        return []
    names: list[dict[str, str]] = []
    for node in root.iter(_q("x:definedName")):
        if len(names) >= MAX_VALIDATIONS:
            break
        entry = {"name": node.get("name", ""), "value": (node.text or "").strip()}
        for key in ("localSheetId", "hidden"):
            value = node.get(key)
            if value is not None:
                entry[key] = value
        if entry["name"]:
            names.append(entry)
    return names


def chart_summaries(archive: zipfile.ZipFile, warnings: list[str]) -> list[dict[str, Any]]:
    """图表缓存数据：系列名、类别与值（不访问外部引用）。"""
    charts: list[dict[str, Any]] = []
    for name in sorted(archive.namelist()):
        if not name.startswith("xl/charts/chart") or not name.endswith(".xml"):
            continue
        if len(charts) >= 100:
            warnings.append("xlsx_chart_limit")
            break
        try:
            root = parse_xml_bytes(archive.read(name))
        except ParseError:
            continue
        series: list[dict[str, Any]] = []
        points = 0
        for ser in root.iter(_q("c:ser")):
            title = ""
            tx = ser.find(_q("c:tx"))
            if tx is not None:
                title = _chart_text(tx)
            cats = _chart_values(ser.find(_q("c:cat")))
            vals = _chart_values(ser.find(_q("c:val")))
            points += len(cats) + len(vals)
            if points > MAX_CHART_POINTS:
                warnings.append("xlsx_chart_points_truncated")
                break
            formula = ""
            ref = ser.find(_q("c:tx"))
            if ref is not None:
                f_node = next(ref.iter(_q("c:f")), None)
                if f_node is not None:
                    formula = (f_node.text or "").strip()
            series.append(
                {
                    "name": title,
                    "formula": formula,
                    "categories": cats,
                    "values": vals,
                }
            )
        charts.append({"part": name, "series": series})
    return charts


def _chart_text(node: Any) -> str:
    cache = None
    for found in node.iter():
        if found.tag in (_q("c:strCache"), _q("c:strLit")):
            cache = found
            break
    if cache is None:
        f_node = next(node.iter(_q("c:f")), None)
        return (f_node.text or "").strip() if f_node is not None else ""
    values = [pt.findtext(_q("c:v"), default="") for pt in cache.iter(_q("c:pt"))]
    return " ".join(v for v in values if v).strip()


def _chart_values(node: Any | None) -> list[str]:
    if node is None:
        return []
    cache = None
    for found in node.iter():
        if found.tag in (
            _q("c:numCache"),
            _q("c:numLit"),
            _q("c:strCache"),
            _q("c:strLit"),
        ):
            cache = found
            break
    if cache is None:
        return []
    pts = list(cache.iter(_q("c:pt")))
    pts.sort(key=lambda p: int(p.get("idx", "0") or 0))
    return [pt.findtext(_q("c:v"), default="") for pt in pts]


def workbook_properties(archive: zipfile.ZipFile) -> dict[str, str]:
    """工作簿属性（docProps/core.xml 与 app.xml）。只取展示字段，不访问外部。"""
    props: dict[str, str] = {}
    core = read_xml_part(archive, "docProps/core.xml")
    if core is not None:
        for key, tag in (
            ("title", "dc:title"),
            ("creator", "dc:creator"),
            ("subject", "dc:subject"),
            ("description", "dc:description"),
            ("keywords", "cp:keywords"),
            ("category", "cp:category"),
            ("created", "dcterms:created"),
            ("modified", "dcterms:modified"),
        ):
            node = core.find(_q(tag))
            if node is not None and (node.text or "").strip():
                props[key] = (node.text or "").strip()
    app = read_xml_part(archive, "docProps/app.xml")
    if app is not None:
        for key, tag in (
            ("application", "ep:Application"),
            ("company", "ep:Company"),
            ("app_version", "ep:AppVersion"),
        ):
            node = app.find(_q(tag))
            if node is not None and (node.text or "").strip():
                props[key] = (node.text or "").strip()
    return props


def part_inventory(archive: zipfile.ZipFile) -> dict[str, int]:
    """图表/透视表/外部链接的存在性统计（只记信号，不访问外部）。"""
    names = archive.namelist()
    return {
        "charts_xml": sum(1 for n in names if n.startswith("xl/charts/chart") and n.endswith(".xml")),
        "pivot_tables": sum(1 for n in names if n.startswith("xl/pivotTables/") and n.endswith(".xml")),
        "external_links": sum(1 for n in names if n.startswith("xl/externalLinks/") and n.endswith(".xml")),
        "media": sum(1 for n in names if n.startswith("xl/media/")),
    }
