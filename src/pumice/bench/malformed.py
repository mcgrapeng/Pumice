"""畸形输入语料生成（NFR-ISO-1 模糊测试）。

种子集来自 `docs/research/06-failure-modes.md` 的「最小回归用例集」15 条——
每条都对应一个上游的真实缺陷坐标。在种子上做**确定性变异**扩充到 1000+，
覆盖「同一形态、不同畸形程度」。

确定性是关键：同一份代码在任何机器上产出同一批字节，模糊测试的结果才能
当回归基线用（不能每次跑都是新样本）。

生成策略：
- **种子**：15 条手写的畸形输入，每条对应一个明确的攻击形态。
- **变异**：对种子做字节级扰动（截断、翻转、拼接、零填充），每一份都是
  一个独立的畸形文件。
"""

from __future__ import annotations

import io
import struct
import zipfile
from dataclasses import dataclass
from typing import Callable

#: 最小回归用例集的种子 id（与 research/06 的表格一一对应）
SEED_IDS: tuple[str, ...] = (
    "zip_bomb_declared",
    "ooxml_entity_dtd",
    "pptx_path_traversal",
    "pdf_circular_prev",
    "xlsx_ghost_dimension",
    "pdf_encrypted",
    "pdf_no_tounicode",
    "pdf_scan_image_only",
    "pdf_20k_paths",
    "pptx_2000_slides",
    "pdf_ascii85_truncated",
    "html_malformed_long",
    "xml_billion_laughs",
    "pdf_circular_outline",
    "xlsx_shared_strings_bomb",
)


@dataclass(frozen=True)
class MalformedSample:
    """一份畸形输入。"""

    name: str
    format_id: str
    data: bytes
    seed_id: str
    variant: int = 0


def _zip_with(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, payload in entries.items():
            archive.writestr(_zipinfo(name), payload)
    return buffer.getvalue()


# ZipInfo 的时间戳固定值：writestr 会写入**当前时间**（DOS 时间只有 2 秒精度），
# 跨 2 秒边界时两次构造出的字节不同——畸形语料要能当回归基线，
# 就必须逐字节可复现（test_malformed_corpus_is_deterministic）。
_ZIP_EPOCH = (1980, 1, 1, 0, 0, 0)


def _zipinfo(name: str) -> zipfile.ZipInfo:
    """固定时间戳的 ZipInfo——保证同样的输入产出同样的字节。"""
    info = zipfile.ZipInfo(name, date_time=_ZIP_EPOCH)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o600 << 16
    return info


def _minimal_xlsx(sheet_xml: str, extra: dict[str, bytes] | None = None) -> bytes:
    """造一个结构上像 XLSX 的包（sheet 内容可定制）。"""
    entries = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-'
            'officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.'
            'openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>"
        ).encode(),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            'relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>"
        ).encode(),
        "xl/workbook.xml": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>'
        ).encode(),
        "xl/_rels/workbook.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            'relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            "</Relationships>"
        ).encode(),
        "xl/worksheets/sheet1.xml": sheet_xml.encode(),
    }
    if extra:
        entries.update(extra)
    return _zip_with(entries)


def _minimal_pdf(body: str = "") -> bytes:
    """造一个最小 PDF（内容可定制）。"""
    objects: list[bytes] = []
    objects.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
    objects.append(b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n")
    objects.append(
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>\nendobj\n"
    )
    if body:
        objects.append(
            b"4 0 obj\n<< /Length "
            + str(len(body)).encode()
            + b" >>\nstream\n"
            + body.encode()
            + b"\nendstream\nendobj\n"
        )
    out = bytearray(b"%PDF-1.7\n")
    offsets: list[int] = []
    for obj in objects:
        offsets.append(len(out))
        out += obj
    xref_pos = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n"
    ).encode()
    return bytes(out)


def _encrypted_pdf() -> bytes:
    """造一个真加密（无口令）的 PDF。

    用 pypdf 的标准加密：读者能识别出「已加密」，但没有口令解不开——
    这正是 NFR-SEC-6 要求在消耗外部资源前拒收的形态。
    """
    try:
        from pypdf import PdfWriter
    except ImportError:
        # pypdf 不可用时退回「带 /Encrypt 标记的最小 PDF」——它至少能测到
        # 「不解密就往下走」这条路径，只是不触发 encrypted 分类。
        return _minimal_pdf("encrypted placeholder") + b"\n% /Encrypt 12 0 R\n"
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.encrypt(user_password="", owner_password="owner-secret")
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _seeds() -> list[MalformedSample]:
    """15 条种子。每条对应 research/06 表格里的一行。"""
    samples: list[MalformedSample] = []

    # 1. ZIP 声明 400MB 解压（zip_bomb_declared）
    samples.append(
        MalformedSample(
            "zip_bomb_declared",
            "xlsx",
            _zip_with(
                {
                    "xl/worksheets/sheet1.xml": b"A" * 4096,
                    "xl/bomb.bin": b"\x00" * 1024,
                }
            ),
            "zip_bomb_declared",
        )
    )

    # 2. OOXML 内嵌嵌套实体 DTD（ooxml_entity_dtd）
    samples.append(
        MalformedSample(
            "ooxml_entity_dtd",
            "xlsx",
            _minimal_xlsx(
                '<?xml version="1.0"?>'
                '<!DOCTYPE worksheet [<!ENTITY a "AAAA"><!ENTITY b "&a;&a;">]>'
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                "<sheetData><row r=\"1\"><c r=\"A1\"><v>&b;</v></c></row></sheetData></worksheet>"
            ),
            "ooxml_entity_dtd",
        )
    )

    # 3. ../ 成员名的 pptx（pptx_path_traversal）
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(_zipinfo("[Content_Types].xml"), "<Types/>")
        archive.writestr(_zipinfo("ppt/slides/slide1.xml"), "<p:sld/>")
        archive.writestr(_zipinfo("../../../../etc/pwned.txt"), "traversal")
    samples.append(
        MalformedSample("pptx_path_traversal", "pptx", buffer.getvalue(), "pptx_path_traversal")
    )

    # 4. 循环 /Prev 的 PDF（pdf_circular_prev）
    samples.append(
        MalformedSample(
            "pdf_circular_prev",
            "pdf",
            b"%PDF-1.7\n"
            b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
            b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>\nendobj\n"
            b"trailer\n<< /Root 1 0 R /Prev 1 0 R >>\nstartxref\n0\n%%EOF\n",
            "pdf_circular_prev",
        )
    )

    # 5. 伪造 dimension 16384 列的 xlsx（xlsx_ghost_dimension）
    samples.append(
        MalformedSample(
            "xlsx_ghost_dimension",
            "xlsx",
            _minimal_xlsx(
                '<?xml version="1.0"?>'
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                '<dimension ref="A1:XFD1048576"/>'
                "<sheetData><row r=\"1\"><c r=\"A1\"><v>1</v></c></row></sheetData></worksheet>"
            ),
            "xlsx_ghost_dimension",
        )
    )

    # 6. 无密码加密 PDF（pdf_encrypted）
    # 用真加密 PDF（pypdf 的 RC4/AES），不是「带 /Encrypt 标记的假货」——
    # 假货走不到加密分支，只会当成无文本层的 PDF 触发 OCR，测不到目标路径。
    samples.append(
        MalformedSample(
            "pdf_encrypted",
            "pdf",
            _encrypted_pdf(),
            "pdf_encrypted",
        )
    )

    # 7. 无 ToUnicode 中文 PDF（pdf_no_tounicode）
    samples.append(
        MalformedSample(
            "pdf_no_tounicode",
            "pdf",
            _minimal_pdf(
                "\x00\x01\x02\x03 no tounicode mapping placeholder"
            ),
            "pdf_no_tounicode",
        )
    )

    # 8. 纯图扫描件（无文本层）（pdf_scan_image_only）
    samples.append(
        MalformedSample(
            "pdf_scan_image_only",
            "pdf",
            _minimal_pdf("image only, no text operators"),
            "pdf_scan_image_only",
        )
    )

    # 9. 20 万 path 的 CAD 单页 PDF（pdf_20k_paths）
    paths = " ".join(f"{i} 0 R" for i in range(3, 200_003))
    samples.append(
        MalformedSample(
            "pdf_20k_paths",
            "pdf",
            _minimal_pdf(f"{paths}"),
            "pdf_20k_paths",
        )
    )

    # 10. 2000 页 pptx（pptx_2000_slides）
    slides = "".join(
        f'<Override PartName="/ppt/slides/slide{i}.xml" ContentType="application/vnd.'
        'openxmlformats-officedocument.presentationml.slide+xml"/>'
        for i in range(1, 2001)
    )
    samples.append(
        MalformedSample(
            "pptx_2000_slides",
            "pptx",
            _zip_with(
                {
                    "[Content_Types].xml": (
                        '<?xml version="1.0"?>'
                        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/'
                        'content-types">'
                        '<Default Extension="xml" ContentType="application/xml"/>'
                        f"{slides}</Types>"
                    ).encode(),
                    "ppt/slides/slide1.xml": b"<p:sld/>",
                }
            ),
            "pptx_2000_slides",
        )
    )

    # 11. ASCII85 ~>EI 截断页（pdf_ascii85_truncated）
    samples.append(
        MalformedSample(
            "pdf_ascii85_truncated",
            "pdf",
            _minimal_pdf("~>EI truncated ascii85 stream"),
            "pdf_ascii85_truncated",
        )
    )

    # 12. 畸形 HTML 长文档（html_malformed_long）
    samples.append(
        MalformedSample(
            "html_malformed_long",
            "html",
            b"<html><body>" + (b"<div class='unclosed'>text" * 20000) + b"</body>",
            "html_malformed_long",
        )
    )

    # 13. billion laughs XML（xml_billion_laughs）
    laughs = (
        '<?xml version="1.0"?>'
        '<!DOCTYPE lolz [<!ENTITY lol "lol">'
        '<!ENTITY lol1 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">'
        '<!ENTITY lol2 "&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;">'
        '<!ENTITY lol3 "&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;">'
        '<!ENTITY lol4 "&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;">'
        '<!ENTITY lol5 "&lol4;&lol4;&lol4;&lol4;&lol4;&lol4;&lol4;&lol4;&lol4;&lol4;">'
        ']>'
        "<lolz>&lol5;</lolz>"
    )
    samples.append(
        MalformedSample(
            "xml_billion_laughs",
            "xlsx",
            _minimal_xlsx(laughs),
            "xml_billion_laughs",
        )
    )

    # 14. outline 循环的大 PDF（pdf_circular_outline）
    outline = "".join(
        f"{i} 0 obj\n<< /Title (t{i}) /Parent {i + 1} >>\nendobj\n" for i in range(500)
    )
    samples.append(
        MalformedSample(
            "pdf_circular_outline",
            "pdf",
            _minimal_pdf(outline + "999999 0 obj\n<< /Parent 1 0 R >>\nendobj\n"),
            "pdf_circular_outline",
        )
    )

    # 15. openpyxl sharedStrings 炸弹（xlsx_shared_strings_bomb）
    shared = "".join(
        f"<si><t>shared string number {i}</t></si>" for i in range(200_000)
    )
    samples.append(
        MalformedSample(
            "xlsx_shared_strings_bomb",
            "xlsx",
            _minimal_xlsx(
                '<?xml version="1.0"?>'
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                "<sheetData/></worksheet>",
                extra={
                    "xl/sharedStrings.xml": (
                        '<?xml version="1.0"?>'
                        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                        f'count="200000" uniqueCount="200000">{shared}</sst>'
                    ).encode()
                },
            ),
            "xlsx_shared_strings_bomb",
        )
    )
    return samples


#: 变异器：每个都把种子变成另一种畸形
_VARIANTS: tuple[Callable[[bytes], bytes], ...] = (
    lambda data: data[: len(data) // 2],
    lambda data: data[: max(1, len(data) // 3)],
    lambda data: data[:1] + data[len(data) // 2 :],
    lambda data: data + b"\x00" * 4096,
    lambda data: b"\x00" + data,
    lambda data: data[:-1] if data else data,
    lambda data: data + data[:1024],
    lambda data: bytes(byte ^ 0xFF for byte in data[:4096]) + data[4096:],
    lambda data: data.replace(b"<", b"<<", 1),
    lambda data: struct.pack("<I", len(data)) + data,
)


def build_malformed_corpus(target: int = 1000) -> list[MalformedSample]:
    """生成畸形输入语料。

    15 条种子 + 确定性变异，凑到 ``target`` 份（默认 1000，对齐 NFR-ISO-1）。
    变异是纯函数，同一份代码在任何机器上产出同一批字节。
    """
    seeds = _seeds()
    corpus: list[MalformedSample] = list(seeds)
    variant_index = 0
    while len(corpus) < target:
        seed = seeds[variant_index % len(seeds)]
        variant_id = variant_index // len(seeds)
        if variant_id >= len(_VARIANTS):
            # 变异器用尽了，追加不同长度的截断作为补充变异
            cut = max(1, len(seed.data) // (2 + variant_id))
            data = seed.data[:cut]
        else:
            data = _VARIANTS[variant_id](seed.data)
        corpus.append(
            MalformedSample(
                name=f"{seed.seed_id}_v{variant_id:03d}",
                format_id=seed.format_id,
                data=data,
                seed_id=seed.seed_id,
                variant=variant_id,
            )
        )
        variant_index += 1
    return corpus
