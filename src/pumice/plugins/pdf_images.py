"""PDF 图片抽取：把页面上的嵌入图片产出成 `ImageBlock`。

**为什么需要**：PDF 解析此前不产出任何 `ImageBlock`（research/16 §3.1 记的
缺口）——PDF 里的图表、插图整块丢失，消费方只拿到文字，看不见「这里有一张图」。
`ImageBlock` 只带 `image_id`（内容哈希，NFR-SEC-8 不暴露路径）与 `caption`
（alt 文本，PDF 的 `/Alt` 基本不存在，这里留 None），不出口图片字节——字节
出口是独立能力（`include_image`），不在本轮。

**为什么用 pdfplumber**：它已经在运行时依赖里（`render_locate` 用它），
`page.images` 直接给出 `x0/x1/top/bottom` 与图片流，拿得到 bbox 与内容哈希。
`pypdf` 的 `page.images` 只有字节、没有位置，还要另外解析内容流算 bbox。

坐标口径：pdfplumber 的 `top`/`bottom` 已经是**左上原点**，除以页高即是
Pumice 的 0..1 归一化口径；`x0`/`x1` 除以页宽。
"""

from __future__ import annotations

import hashlib
from io import BytesIO
from typing import Any

from pumice.plugins.common import clamp_bbox
from pumice.schema import ImageBlock

#: 小于这个面积（占整页比例）的图片一律跳过——那是装饰性小图标（项目符号、
#: 分隔线、水印角标）。1e-4 约等于 100pt 页上的 6x6pt，远小于任何有内容的图。
MIN_AREA_RATIO = 1e-4


def _image_digest(stream: Any) -> str | None:
    """图片内容哈希。解不出像素（损坏/不支持的滤镜）返回 None。"""
    try:
        data = stream.get_data()
    except Exception:  # noqa: BLE001 - 单张图读不出来就跳过
        return None
    if not data:
        return None
    return f"sha256:{hashlib.sha256(data).hexdigest()[:16]}"


def page_images(data: bytes, pages: tuple[int, ...] | None = None) -> dict[int, tuple[ImageBlock, ...]]:
    """按页抽出嵌入图片，返回 `{页号: ImageBlock 元组}`。

    失败不影响文本主路径——图片是增量能力，`pdfplumber` 打不开就返回空表。
    """
    try:
        import pdfplumber
    except ImportError:  # pragma: no cover - 依赖缺失由准入期拦住
        return {}
    result: dict[int, tuple[ImageBlock, ...]] = {}
    try:
        with pdfplumber.open(BytesIO(data)) as pdf:
            for index, page in enumerate(pdf.pages):
                if pages is not None and index not in pages:
                    continue
                width = float(page.width or 0)
                height = float(page.height or 0)
                if width <= 0 or height <= 0:
                    continue
                blocks: list[ImageBlock] = []
                seen: set[str] = set()
                for item in getattr(page, "images", ()) or ():
                    digest = _image_digest(item.get("stream"))
                    if digest is None or digest in seen:
                        continue
                    box = clamp_bbox(
                        float(item.get("x0", 0.0)) / width,
                        float(item.get("top", 0.0)) / height,
                        float(item.get("x1", 0.0)) / width,
                        float(item.get("bottom", 0.0)) / height,
                    )
                    if box is None:
                        continue
                    if (box.x1 - box.x0) * (box.y1 - box.y0) < MIN_AREA_RATIO:
                        continue
                    seen.add(digest)
                    blocks.append(
                        ImageBlock(page_number=index, page_label=str(index + 1), bbox=box, image_id=digest)
                    )
                if blocks:
                    result[index] = tuple(blocks)
    except Exception:  # noqa: BLE001 - 图片抽取是增量能力，失败不该拖垮文本主路径
        return {}
    return result
