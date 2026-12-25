"""插件公共层：HTML 表格、坐标归一化与安全预算。

跨格式共用：表格 HTML 构造、UTF-16 偏移计数、坐标归一化、图片标识，
以及 ZIP/XML 安全预算（NFR-SEC-8/9、NFR-LIM-6/7/8）。Office 三格式各自
直读 OOXML/工作簿 XML，PDF 侧只用其中的表格与坐标工具。
"""

from __future__ import annotations

import hashlib
import zipfile
from collections.abc import Mapping, Sequence
from html import escape
from io import BytesIO
from typing import Any

from pumice.errors import ParseError
from pumice.schema import BBox

MAX_ZIP_MEMBERS = 10_000
MAX_ZIP_RATIO = 100
MAX_ZIP_TOTAL_BYTES = 500 * 1024 * 1024
# 单成员的压缩比上限与解压体积下限。
#
# **压缩比高本身不是炸弹信号**：合法的 EMF/WMF 与重复内容 XML 可达
# 100~400x。只有「压缩比超阈值」**且**「解压体积达到绝对下限」的成员
# 才判炸弹——解压峰值只与绝对体积相关，小体积成员即便 ratio 极高，
# 解压峰值也有界。
#
# 抄 file-parser-api 的 `member_bomb_ratio`（同一设计，阈值取同量级）。
MAX_ZIP_MEMBER_RATIO = 400
MAX_ZIP_MEMBER_MIN_BYTES = 10 * 1024 * 1024
MAX_SPAN_CELLS = 1_000_000
MAX_TABLE_GRID_CELLS = 2_000_000


def utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def basis_credential(text: str) -> tuple[int, str]:
    """基底凭据：`(UTF-16 码元长度, UTF-16 字节的 SHA-256)`。

    消费方比对这两个值确认自己手里的基底与解析时是同一段文本——**长度不等即
    偏移不可用**（research/02 §5.1）。没有凭据的偏移等于没有校验：长度恰好
    相等但内容不同的情况（两篇文档同一位置的块）会静默错位。

    哈希按 UTF-16 字节算，与 `char_start` / `char_end` 的计量单位一致——消费方
    重建基底时按同一口径哈希即可比对。
    """
    raw = text.encode("utf-16-le")
    return len(raw) // 2, hashlib.sha256(raw).hexdigest()


def basis_fields(text: str, basis: str) -> dict[str, object]:
    """给块构造用的 `char_unit` / `char_basis` / 凭据三件套。

    `basis` 必须是 `CharBasis` 的三个值之一（`source_text` / `parsed_blocks` /
    `page_text`），`text` 是**该块所属的基底全文**——不是块自己的文本：

    - `source_text`：源文件全文
    - `parsed_blocks`：块文本按序 `\n` 连接的序列
    - `page_text`：本页文本

    块级偏移与凭据必须出自同一段基底，否则 `basis[start:end]` 取不回块文本。
    """
    length, digest = basis_credential(text)
    return {
        "char_unit": "utf16",
        "char_basis": basis,
        "char_basis_length": length,
        "char_basis_sha256": digest,
    }


def parsed_blocks_basis(texts: Sequence[str]) -> str:
    """`parsed_blocks` 基底：块文本按序用 `\\n` 连接。

    与各插件的 `offset += utf16_len(text) + 1` 累加口径**逐字节一致**——那 `+ 1`
    就是这个连接符。所以 `basis[start:end]` 能取回块文本。

    传进来的 `texts` 必须与构造块时传给 `char_end` 的是同一批字符串（同样的
    strip、同样的顺序），否则凭据与偏移对不上。
    """
    return "\n".join(texts)


#: 构造块时展开的基底标识（凭据由 `attach_basis` 事后补——基底全文要等全部
#: 块建完才知道，但基底**名字**是构造时就确定的）。
SOURCE_TEXT_FIELDS: dict[str, object] = {"char_unit": "utf16", "char_basis": "source_text"}
PARSED_BLOCKS_FIELDS: dict[str, object] = {
    "char_unit": "utf16",
    "char_basis": "parsed_blocks",
}
PAGE_TEXT_FIELDS: dict[str, object] = {"char_unit": "utf16", "char_basis": "page_text"}


def attach_basis(
    blocks: Sequence[Any], texts: Sequence[str], basis: str = "parsed_blocks"
) -> tuple[Any, ...]:
    """给已建好的块补上**凭据**（基底标识在构造时已给）。

    偏移在循环里累加，基底全文要等全部块建完才知道——所以先按现有口径建块，
    再回头统一补 `char_basis_length` / `char_basis_sha256`。

    **只给有偏移的块补**：`TableBlock` / `ImageBlock` 常常不带 `char_start`
    （`ImageBlock` 干脆没有这个字段），凭空补凭据会让「凭据存在但偏移不可用」
    反过来。用 `getattr` 而不是属性访问——块的字段集不齐。

    `texts` 必须是**累加 offset 时用的那批字符串**（同顺序、同 strip 口径），
    不是块的 `text` 字段——两者在少数插件里不同（`office_pptx` 累加的是
    `text.strip()`，块里存的是原样）。
    """
    fields = basis_fields(parsed_blocks_basis(texts), basis)
    credentials = {
        "char_basis_length": fields["char_basis_length"],
        "char_basis_sha256": fields["char_basis_sha256"],
    }
    return tuple(
        block.model_copy(update=credentials)
        if getattr(block, "char_start", None) is not None
        else block
        for block in blocks
    )


#: 链接 scheme 白名单。只放**导航语义**明确的 scheme。
#:
#: 不放 `data:`：它能装 `text/html` 载荷，`<a href="data:text/html,...">` 点击
#: 后在部分浏览器里当页面执行。不放 `file:`：本地路径，会泄漏宿主文件系统结构
#: （NFR-SEC-8）。不放 `vbscript:` / `javascript:`：脚本执行。
_SAFE_URL_SCHEMES = frozenset({"http", "https", "mailto", "tel", "ftp", "ftps"})


def sanitize_url(raw: str | None) -> str | None:
    """把文档里的链接目标收敛到安全 scheme；不安全返回 `None`。

    **为什么必须过闸**：Office 三格式（DOCX / PPTX / XLSX）从 OOXML 关系表里
    直接读 `target_ref`，不做任何校验——文档里的 `javascript:alert(1)` 会原样
    落进 `extra.pumice__blocks[].links`，前端一点就执行。Markdown 侧侥幸没
    事，是因为 `markdown-it` 的 `validateLink` 在 tokenizer 层就丢了危险
    scheme，**那是依赖的副作用，不是我们的设计**——换解析器或加扩展就没了。

    所以这一层是统一的闸，不依赖任何解析库的默认行为。

    无 scheme 的相对路径（`/a/b`、`./x`、`#anchor`、`../y`）放行——它们不是
    scheme 攻击面。空白与控制字符先剥掉再看 scheme：`java\\tscript:` 这类
    混淆靠的就是控制字符插在 scheme 中间。

    返回 `None` 表示「这个链接不该出现」，调用方应当丢弃它而不是记一条
    warning——静默丢弃比带着危险 URL 更安全。
    """
    if not raw:
        return None
    # 控制字符与空白在 scheme 里没有合法语义，剥掉再判——防
    # `java\nscript:` / `\x01javascript:` 这类混淆。
    stripped = "".join(ch for ch in raw if ch.isprintable()).strip()
    if not stripped:
        return None
    head, sep, _rest = stripped.partition(":")
    if not sep:
        # 没有冒号 → 相对路径 / 锚点，放行。
        return stripped
    # 冒号前含空白 → **拒**，不能当相对路径放行。
    #
    # RFC 3986 的 scheme 是 `ALPHA *( ALPHA / DIGIT / "+" / "-" / "." )`，不含
    # 空白；但浏览器解析 scheme 时**容忍**其中的空白与控制字符——所以
    # `javascript :alert(1)` 在浏览器里等价于 `javascript:alert(1)`，而它过不了
    # 下面的 scheme 合法性检查、会落到「不是 scheme」的放行分支。必须在这里
    # 显式拒掉。
    if any(ch.isspace() for ch in head):
        return None
    # scheme 必须以字母开头且只含字母数字 `+` `-` `.`（RFC 3986）。
    # 否则它不是 scheme（`12:30` 是时间——数字开头，无 scheme 风险）。
    if not head or not head[0].isalpha():
        return stripped
    if not all(ch.isalnum() or ch in "+-." for ch in head):
        return None
    if head.lower() in _SAFE_URL_SCHEMES:
        return stripped
    return None


def image_id(blob: bytes) -> str:
    """图片稳定标识。只暴露哈希，不暴露任何本地路径（NFR-SEC-8）。"""
    return f"sha256:{hashlib.sha256(blob).hexdigest()[:16]}"


def clamp_bbox(x0: float, y0: float, x1: float, y1: float) -> BBox | None:
    """把任意来源坐标收敛到 0..1 左上原点；无有效面积返回 None。"""
    if not all(isinstance(v, (int, float)) for v in (x0, y0, x1, y1)):
        return None
    left, right = sorted((x0, x1))
    top, bottom = sorted((y0, y1))
    left = min(1.0, max(0.0, float(left)))
    right = min(1.0, max(0.0, float(right)))
    top = min(1.0, max(0.0, float(top)))
    bottom = min(1.0, max(0.0, float(bottom)))
    if right <= left or bottom <= top:
        return None
    return BBox(x0=left, y0=top, x1=right, y1=bottom)


def table_html(
    rows: Sequence[Sequence[str]],
    spans: Mapping[tuple[int, int], tuple[int, int]] | None = None,
) -> str:
    """把二维文本与合并区间拼成无损 HTML 表格（ADR-003 主形式）。

    `spans[(row, col)] = (rowspan, colspan)`；被合并覆盖的格自动跳过。
    """
    spans = dict(spans or {})
    covered: set[tuple[int, int]] = set()
    max_col = max((len(row) for row in rows), default=0)
    max_row = len(rows)
    for (row, col), (rowspan, colspan) in spans.items():
        if row < 0 or col < 0 or rowspan < 1 or colspan < 1 or rowspan * colspan > MAX_SPAN_CELLS:
            raise ParseError("too_large", "表格合并区间超出上限")
        max_row = max(max_row, row + rowspan)
        max_col = max(max_col, col + colspan)
        if max_row * max_col > MAX_TABLE_GRID_CELLS:
            raise ParseError("too_large", "表格网格超出上限")
        for r in range(row, row + rowspan):
            for c in range(col, col + colspan):
                if (r, c) != (row, col):
                    covered.add((r, c))

    parts = ["<table>"]
    for r in range(max_row):
        row = list(rows[r]) if r < len(rows) else []
        if len(row) < max_col:
            row.extend([""] * (max_col - len(row)))
        parts.append("<tr>")
        for c in range(max_col):
            if (r, c) in covered:
                continue
            rowspan, colspan = spans.get((r, c), (1, 1))
            attrs = ""
            if rowspan > 1:
                attrs += f' rowspan="{rowspan}"'
            if colspan > 1:
                attrs += f' colspan="{colspan}"'
            parts.append(f"<td{attrs}>{escape(str(row[c]))}</td>")
        parts.append("</tr>")
    parts.append("</table>")
    return "".join(parts)


def open_zip_safely(data: bytes) -> zipfile.ZipFile:
    """按 NFR-LIM-6/7 检查 ZIP 预算后再交给 OOXML 部件读取。"""
    try:
        archive = zipfile.ZipFile(BytesIO(data))
    except (zipfile.BadZipFile, OSError) as exc:
        raise ParseError("corrupt", "压缩容器无法解析") from exc
    infos = archive.infolist()
    if len(infos) > MAX_ZIP_MEMBERS:
        archive.close()
        raise ParseError("too_large", "ZIP 成员数超出上限")
    total = sum(max(0, info.file_size) for info in infos)
    compressed = sum(max(0, info.compress_size) for info in infos)
    if total > MAX_ZIP_TOTAL_BYTES:
        archive.close()
        raise ParseError("too_large", "ZIP 解压后体积超出上限")
    if compressed == 0 and total > 0:
        archive.close()
        raise ParseError("too_large", "ZIP 压缩比超出上限")
    # 整体压缩比只在「解压体积达到绝对下限」时才判——小体积成员即便
    # ratio 极高，解压峰值也有界（合法的 EMF/WMF 与重复内容 XML 能到
    # 100~400x）。没有这层下限，整体检查会比成员级检查更严，
    # 成员级闸就永远不会单独触发。
    if (
        compressed
        and total > compressed * MAX_ZIP_RATIO
        and total >= MAX_ZIP_MEMBER_MIN_BYTES
    ):
        archive.close()
        raise ParseError("too_large", "ZIP 压缩比超出上限")
    # 单成员级：总体压缩比合格，但某个成员可能是压缩炸弹。
    # 典型形态是「1 KB 压缩 → 500 MB 解压」——总体积在 500 MB 闸内，
    # 但解压瞬时吃爆内存。
    for info in infos:
        member_size = max(0, info.file_size)
        member_compressed = max(0, info.compress_size)
        if member_compressed <= 0:
            continue
        if (
            member_size // member_compressed > MAX_ZIP_MEMBER_RATIO
            and member_size >= MAX_ZIP_MEMBER_MIN_BYTES
        ):
            archive.close()
            raise ParseError("too_large", "ZIP 单成员压缩比超出上限")
    return archive


MAX_XML_PART_BYTES = 64 * 1024 * 1024
MAX_XML_DEPTH = 100


def parse_xml_bytes(raw: bytes) -> Any:
    """禁用实体与网络访问解析 XML（NFR-LIM-8 / NFR-SEC-9）。"""
    if len(raw) > MAX_XML_PART_BYTES:
        raise ParseError("too_large", "XML 部件超出上限")
    import lxml.etree as etree  # type: ignore[import-untyped]

    if b"<!entity" in raw.lower() or b"<!doctype" in raw.lower():
        raise ParseError("corrupt", "XML 实体声明不被允许")
    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        huge_tree=False,
        recover=False,
    )
    try:
        root = etree.fromstring(raw, parser=parser)
    except Exception as exc:  # noqa: BLE001 - XML 解析失败统一收敛
        raise ParseError("corrupt", "XML 结构无法解析") from exc
    _check_depth(root)
    return root


def _check_depth(root: Any) -> None:
    stack = [(root, 1)]
    while stack:
        node, depth = stack.pop()
        if depth > MAX_XML_DEPTH:
            raise ParseError("corrupt", "XML 嵌套深度超出上限")
        stack.extend((child, depth + 1) for child in node if isinstance(child.tag, str))


def read_xml_part(archive: zipfile.ZipFile, name: str) -> Any | None:
    """读取指定部件；不存在返回 None，存在则走安全解析。"""
    try:
        raw = read_zip_member(archive, name)
    except KeyError:
        return None
    except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
        raise ParseError("corrupt", "压缩容器部件无法读取") from exc
    if raw is None:
        return None
    return parse_xml_bytes(raw)


#: docProps 部件的命名空间（OOXML 三格式共用同一套，路径也相同）。
_DOCPROPS_NS = {
    "cp": "http://schemas.openxmlformats.org/package/2006/metadata/core-properties",
    "dc": "http://purl.org/dc/elements/1.1/",
    "dcterms": "http://purl.org/dc/terms/",
    "ep": "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties",
}

#: `docProps/core.xml` 的字段（键 → 标签）。
_CORE_FIELDS = (
    ("title", "dc:title"),
    ("creator", "dc:creator"),
    ("subject", "dc:subject"),
    ("description", "dc:description"),
    ("keywords", "cp:keywords"),
    ("category", "cp:category"),
    ("created", "dcterms:created"),
    ("modified", "dcterms:modified"),
)

#: `docProps/app.xml` 的字段。
_APP_FIELDS = (
    ("application", "ep:Application"),
    ("company", "ep:Company"),
    ("app_version", "ep:AppVersion"),
)


def docprops(archive: zipfile.ZipFile) -> dict[str, str]:
    """文档属性（`docProps/core.xml` + `app.xml`）。只取展示字段，不访问外部。

    OOXML 三格式（xlsx / docx / pptx）的 docProps 部件**结构完全相同**——同样的
    两个文件、同样的命名空间、同样的字段名，区别只在 `app.xml` 里统计的条目
    （xlsx 记工作表数、docx 记页数/字数、pptx 记幻灯片数），那些是格式特有的
    计数，不进这个通用层。

    空字段不写入——消费方要能分辨「没有这个属性」与「属性是空字符串」。
    """
    props: dict[str, str] = {}
    for part, fields in (
        ("docProps/core.xml", _CORE_FIELDS),
        ("docProps/app.xml", _APP_FIELDS),
    ):
        try:
            root = read_xml_part(archive, part)
        except ParseError:
            # docProps 是增量能力：畸形部件不该拖垮正文解析。
            continue
        if root is None:
            continue
        for key, tag in fields:
            prefix, local = tag.split(":", 1)
            node = root.find(f"{{{_DOCPROPS_NS[prefix]}}}{local}")
            text = (node.text or "").strip() if node is not None else ""
            if text:
                props[key] = text
    return props


def read_zip_member(
    archive: zipfile.ZipFile,
    name: str,
    limit: int = MAX_XML_PART_BYTES,
) -> bytes | None:
    """按真实解压字节上限读取成员，防止 ZIP header 谎报 file_size。"""
    info = archive.getinfo(name)
    if info.file_size > limit:
        raise ParseError("too_large", "XML 部件超出上限")
    chunks: list[bytes] = []
    total = 0
    with archive.open(info) as stream:
        while True:
            chunk = stream.read(min(1 << 20, limit + 1 - total))
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise ParseError("too_large", "XML 部件超出上限")
            chunks.append(chunk)
    return b"".join(chunks)


def precheck_xml_parts(
    archive: zipfile.ZipFile,
    prefixes: tuple[str, ...],
    soft_limit_bytes: int = 0,
) -> list[str]:
    """在交给 OOXML 库解析前，先按同一预算检查每个 XML 部件。

    python-docx / python-pptx / calamine 各自内部用 lxml 或 Rust 解析 XML；
    它们不保证 XMLEntity/深度预算与 Pumice 一致。这里先读一遍待处理部件：
    实体声明、DOCTYPE、嵌套深度或单部件大小超限在进入引擎前拒绝
    （NFR-LIM-8 / NFR-SEC-9）。

    Args:
        soft_limit_bytes: 超过这个字节数的部件走「软超限」——不全文解析，
            改为流式扫描实体声明与 DOCTYPE。真正的安全检查（实体/DOCTYPE）
            仍然生效，只是省掉全文解析的内存开销。返回被软超限跳过的部件名。

    大表格的 sheet XML 可以到上百 MB（10 万行 × 20 列），全文读进内存既慢
    又没必要：安全预算关心的是实体与深度，不是体积。体积由 NFR-LIM-4/5 的
    单元格预算与 NFR-LIM-1 的文件字节预算兜底。
    """
    checked = 0
    soft_skipped: list[str] = []
    for info in archive.infolist():
        name = info.filename
        lowered = name.lower()
        if not (lowered.endswith(".xml") or lowered.endswith(".rels")):
            continue
        if prefixes and not name.startswith(prefixes):
            continue
        checked += 1
        if checked > MAX_ZIP_MEMBERS:
            raise ParseError("too_large", "XML 部件数量超出上限")
        if soft_limit_bytes and info.file_size > soft_limit_bytes:
            # 体积超软限：只做实体/DOCTYPE 的流式扫描，不做全文解析。
            _scan_for_entities(archive, name)
            soft_skipped.append(name)
            continue
        try:
            raw = read_zip_member(archive, name)
        except (KeyError, zipfile.BadZipFile, OSError, RuntimeError) as exc:
            raise ParseError("corrupt", "压缩容器部件无法读取") from exc
        if raw is None:
            raise ParseError("corrupt", "压缩容器部件无法读取")
        parse_xml_bytes(raw)
    return soft_skipped


def _scan_for_entities(archive: zipfile.ZipFile, name: str) -> None:
    """流式扫描 XML 部件里的实体声明与 DOCTYPE。

    大部件不能全文读进内存，但实体炸弹的信号（``<!ENTITY`` / ``<!DOCTYPE``）
    只在文件头附近出现，所以按块扫描前若干字节即可判定。
    """
    head_limit = 1 << 20
    scanned = b""
    try:
        with archive.open(name) as stream:
            while len(scanned) < head_limit:
                chunk = stream.read(min(1 << 16, head_limit - len(scanned)))
                if not chunk:
                    break
                scanned += chunk
    except (KeyError, zipfile.BadZipFile, OSError, RuntimeError) as exc:
        raise ParseError("corrupt", "压缩容器部件无法读取") from exc
    lowered = scanned.lower()
    if b"<!entity" in lowered or b"<!doctype" in lowered:
        raise ParseError("corrupt", "XML 实体声明不被允许")


def apply_render_locations(
    data: bytes,
    blocks: list[Any],
    ctx: Any,
    warnings: list[str],
) -> None:
    """给流式文档的块补上渲染坐标（可选增强）。

    DOCX/XLSX 是流式文档，OOXML 里没有页面概念——段落只有文档流位置。
    Docling 维护者的正式答复是「先转 PDF 再摄入」（discussion #997）。
    这里走同一条路：渲染成 PDF，在渲染结果上定位块的文字。

    **默认关闭**：渲染要起 LibreOffice（约 3 秒/份），每次解析都付这个
    成本不值。需要坐标的调用方显式开 `renderLocate` 选项。

    **失败不阻断**：渲染或定位失败只记 warning——坐标是增强，不是必需。
    """
    options = getattr(ctx, "options", None) or {}
    if not options.get("renderLocate"):
        return

    from pumice.plugins.render_locate import locate_blocks
    from pumice.plugins.soffice import convert_to_pdf

    try:
        rendered = convert_to_pdf(data, ctx)
    except Exception:  # noqa: BLE001 - 渲染失败不该让解析失败
        warnings.append("render_locate_failed")
        return

    located = locate_blocks(blocks, rendered)
    if not located:
        warnings.append("render_locate_no_match")
        return
    for index, (page_number, bbox) in located.items():
        blocks[index] = blocks[index].model_copy(
            update={"bbox": bbox, "page_number": page_number}
        )
    warnings.append(f"render_locate_ok:{len(located)}")
