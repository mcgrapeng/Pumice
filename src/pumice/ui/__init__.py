"""解析可视化界面（静态资源）。

零构建：单页 HTML + 内联 CSS/JS，pdf.js 从 `vendor/` 本地加载。客户私有化
环境没有外网，也不该为了看个界面引入 Node 工具链。

设计依据见 docs/research/12-visualization-and-architecture-benchmark.md：

- **bbox 叠加用 SVG `viewBox` + `clipPath` 反白**（抄 `@docling/docling-components`
  的 `ImgPage.ts`，MIT）——未选中的区域压暗、选中的区域保留原图。
- **坐标与页面尺寸解耦**（抄 RAGFlow `document-util.ts`）：后端给 0..1 归一化
  坐标，渲染时才乘当前页 viewport——缩放、换设备不必重新解析。
- **注解层四条 `pointer-events` 规则**（抄 pdf.js `annotation_layer_builder.css`）：
  容器不接收指针、每个矩形才接收——叠加层不挡住滚轮与文本选择。
- **只显示结构健康度，不显示解析准确率**（抄 Docling 的用词纪律）：线上没有
  gold，报「准确率」是骗客户。四档等级给客户，原始分数只进日志。
"""

from __future__ import annotations

from pathlib import Path

UI_DIR = Path(__file__).parent
INDEX_HTML = UI_DIR / "index.html"
VENDOR_DIR = UI_DIR / "vendor"


def index_html() -> str:
    """可视化页面的 HTML。"""
    return INDEX_HTML.read_text(encoding="utf-8")
