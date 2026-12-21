"""解析可视化界面（静态资源）。

**构建产物模式（默认）**：`frontend/` 里的 React 源码经 Vite 编译到
`dist/`，随 wheel 分发。客户机零 Node、离线可用——Node 只存在于开发机与
CI 编译阶段，编译完就是纯静态文件（ADR-014）。

**回退模式**：`index.html` 是手写的单文件版本（内联 CSS/JS，pdf.js 从
`vendor/` 本地加载）。构建产物缺失时用它，保证「没编译也能看」。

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
DIST_DIR = UI_DIR / "dist"
DIST_INDEX = DIST_DIR / "index.html"
DIST_ASSETS = DIST_DIR / "assets"


def has_build() -> bool:
    """构建产物是否就位。"""
    return DIST_INDEX.is_file() and DIST_ASSETS.is_dir()


def index_html() -> str:
    """可视化页面的 HTML。

    有构建产物就用它，没有就退回手写单文件。
    """
    if has_build():
        return DIST_INDEX.read_text(encoding="utf-8")
    return INDEX_HTML.read_text(encoding="utf-8")
