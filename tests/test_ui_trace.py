"""溯源层的 SVG 几何断言。

这些断言拦住的是「看起来对、实际不生效」的回归——比如反白用两个并列
<rect> 时 clip-rule="evenodd" 根本不挖洞（每个 shape 独立），页面照常
渲染、CI 全绿，但选中块并没有被反白。

结构断言读**源码**（事实源），产物断言读**构建产物**（保证测的是已上线
的版本——源码改了没重新构建时，产物断言会失败）。
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
TRACE_SRC = REPO / "frontend" / "src" / "components" / "TraceLayer.tsx"
DIST_ASSETS = REPO / "src" / "pumice" / "ui" / "dist" / "assets"


@pytest.fixture(scope="module")
def source() -> str:
    return TRACE_SRC.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def bundle() -> str:
    candidates = sorted(DIST_ASSETS.glob("index-*.js"))
    assert candidates, f"构建产物不存在：{DIST_ASSETS}（先在 frontend/ 跑 npm run build）"
    return candidates[0].read_text(encoding="utf-8", errors="ignore")


def _clip_path_block(src: str) -> str:
    """取 <clipPath> ... </clipPath> 之间的内容。"""
    m = re.search(r"<clipPath[^>]*>(.*?)</clipPath>", src, re.S)
    assert m, "源码里找不到 <clipPath>"
    return m.group(1)


def test_clip_path_contains_single_path(source: str):
    """反白的裁剪路径必须是**单个 path**。

    clip-rule="evenodd" 只在同一个 shape 的多条子路径之间生效。写成两个
    并列的 <rect>（全页 + 选中块）会被当成两个独立 shape，洞挖不出来——
    页面照常渲染，反白却完全不生效。
    """
    block = _clip_path_block(source)
    paths = re.findall(r"<path\b", block)
    rects = re.findall(r"<rect\b", block)
    assert len(paths) == 1, f"clipPath 里应有且只有一个 <path>，实际 {len(paths)} 个"
    assert not rects, (
        "clipPath 里出现了 <rect>——并列的 rect 是独立 shape，"
        "evenodd 不会在它们之间挖洞（这就是反白失效的根因）"
    )


def test_evenodd_rule_is_set_on_the_path(source: str):
    """evenodd 必须落在那个 path 上。"""
    block = _clip_path_block(source)
    assert re.search(r"<path[^>]*clipRule=\"evenodd\"", block), (
        "clipPath 里的 path 没有 clipRule=\"evenodd\"，洞不会被挖出来"
    )


def test_clip_path_d_has_outer_and_hole_in_one_string(source: str):
    """外框与洞必须拼进同一个 d 字符串。"""
    m = re.search(r"const clipPathD = useMemo\(\(\) => \{(.*?)\}, \[", source, re.S)
    assert m, "源码里找不到 clipPathD 的计算"
    body = m.group(1)
    assert "outer" in body and "hole" in body, (
        "clipPathD 应当把外框（outer）与选中块（hole）合成一个 d"
    )
    assert re.search(r"return\s+`\$\{outer\}\s+\$\{hole\}`", body), (
        "clipPathD 应当把 outer 与 hole 用空格拼成同一个 d——"
        "分成两个 shape 就挖不出洞"
    )


def test_zoom_cancels_pending_render(source: str):
    """换缩放前必须 cancel 同一 canvas 上未完成的渲染。

    否则 pdf.js 抛 "Cannot use the same canvas during multiple render()
    operations"，且旧 canvas 尺寸留在页面上，bbox 叠加层与文字错位。
    """
    viewport = (REPO / "frontend" / "src" / "components" / "DocumentViewport.tsx").read_text(
        encoding="utf-8"
    )
    assert "renderTasksRef" in viewport, "缺少未完成渲染任务的跟踪"
    assert re.search(r"\.cancel\(\)", viewport), "没有 cancel 未完成渲染任务的调用"
    # cancel 必须发生在设置 canvas.width 之前。
    cancel_at = viewport.find(".cancel()")
    width_at = viewport.find("canvas.width =")
    assert cancel_at != -1 and width_at != -1
    assert cancel_at < width_at, (
        "cancel 必须在改 canvas.width 之前——否则旧渲染还在跑，"
        "pdf.js 会抛「同一 canvas 不能并发渲染」"
    )


def test_selection_scrolls_to_the_block_not_the_page():
    """选中块时必须滚到**那个块**，不能只滚到那一页。

    这是「反白看着没生效」的一个真实根因：一页在 140% 下高 1178px，
    视口只有约 836px。滚整页并居中时页面顶部 342px 被裁掉，选中的标题块
    （页内 y 0.077）落在被裁掉的半截里——反白的洞挖出来了，但洞在画面
    外，看上去就是整页一起变暗。

    所以必须按 bbox 换算页内偏移再滚，而不是 scrollIntoView 整页。
    """
    viewport = (REPO / "frontend" / "src" / "components" / "DocumentViewport.tsx").read_text(
        encoding="utf-8"
    )
    # 不能再有「滚整页居中」这条主路径。虚拟化之后整页的偏移走
    # `measurementsCache[...].start`，无 bbox 的回退分支允许存在，但主路径
    # 必须按 bbox 换算页内偏移。
    assert 'scrollIntoView({ behavior: "smooth", block: "center" })' not in viewport, (
        "选中断言里出现了居中整页的滚动——主路径必须按 bbox 精确滚动"
    )
    # 主路径要按 bbox 换算偏移（0..1 归一化 × 页面渲染尺寸）。
    assert "block.bbox.y0 * view.height" in viewport, "选中滚动没有用 bbox 换算页内偏移"
    assert "block.bbox.x0 * view.width" in viewport, "选中滚动没有用 bbox 换算页内横向偏移"
    # 必须滚到滚动容器上，而不是靠 scrollIntoView 推算。
    assert "scroller.scrollTo(" in viewport, "选中滚动没有精确控制滚动容器的位置"
    # 目标位置：把块放在视口偏上 1/3 处，上方留白给上下文。
    assert "scroller.clientHeight / 3" in viewport, "选中块没有被定位到视口的合理位置"


def test_bundle_is_fresh(bundle: str):
    """产物里必须含当前的实现特征——源码改了没重新构建时这里会失败。"""
    # 反白的几何是模板字面量，特征是「外框 + 洞」拼成一个 d。
    assert re.search(r"M0 0 H\$\{[^}]+\} V\$\{[^}]+\} H0 Z", bundle), (
        "产物里找不到反白的外框子路径——构建产物与源码不同步，先跑 npm run build"
    )
    assert "cancel" in bundle, "产物里找不到渲染任务的 cancel 调用"


def test_no_external_resource_urls(bundle: str):
    """产物里不能有外网资源地址（私有化环境无外网）。

    白名单只有一份：`frontend/scripts/check-external-refs.py` 的 ALLOWED_HOSTS。
    以前这里手写了一份，两边一漂就对不上——CI 看到的外网引用跟测试不一样。
    """
    spec = importlib.util.spec_from_file_location(
        "check_external_refs",
        REPO / "frontend" / "scripts" / "check-external-refs.py",
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    for host in re.findall(r"https?://([a-zA-Z0-9.-]+)", bundle):
        assert any(host.endswith(h) for h in module.ALLOWED_HOSTS), (
            f"产物里有外网引用：{host}"
        )


def test_text_layer_is_wired_into_the_viewport():
    """文字层必须接进原文视图：canvas 上的字本身选不了、搜不到。"""
    viewport = (REPO / "frontend" / "src" / "components" / "DocumentViewport.tsx").read_text(
        encoding="utf-8"
    )
    assert "pdfjsLib.TextLayer" in viewport, "没有创建 pdf.js 的 TextLayer"
    assert 'className="textLayer"' in viewport, "页面上没有挂文字层容器"
    assert "--total-scale-factor" in viewport, "文字层没设缩放因子，坐标会错位"


def test_text_layer_css_exists():
    """文字层样式必须在：没有它就只是叠了一堆可见的重复文字。

    样式拆到了 `styles/pdf.css`（入口 `index.css` 用 @import 引它）。
    """
    css = (REPO / "frontend" / "src" / "styles" / "pdf.css").read_text(encoding="utf-8")
    assert ".textLayer" in css, "pdf.css 里没有文字层样式"
    assert ".textLayer :is(span, br)" in css, "文字层的 span 没设透明/定位"
    # 入口必须真的引它，否则样式不进产物。
    index = (REPO / "frontend" / "src" / "index.css").read_text(encoding="utf-8")
    assert "./styles/pdf.css" in index, "index.css 没有 @import pdf.css"


def test_table_blocks_render_real_html():
    """表格块要渲染真表格，不能 stripHtml 成一行字（行列合并会全丢）。"""
    table = (REPO / "frontend" / "src" / "components" / "BlockTable.tsx").read_text(
        encoding="utf-8"
    )
    assert "dangerouslySetInnerHTML" in table, "表格块没有渲染 HTML"
    # 表格在块列表里**就地展开**（那里有横向空间），不在侧栏重复渲染。
    blocks = (REPO / "frontend" / "src" / "components" / "BlockList.tsx").read_text(
        encoding="utf-8"
    )
    assert "BlockTable" in blocks, "块列表没有用真表格渲染"
    # 侧栏不得重复渲染同一张表——两张表各滚各的，且窄栏里会逐字换行。
    bar = (REPO / "frontend" / "src" / "components" / "BlockDetailBar.tsx").read_text(
        encoding="utf-8"
    )
    assert "BlockTable" not in bar, "详情栏重复渲染了表格（应只在块列表就地展开）"


def test_text_formats_have_a_source_view():
    """markdown/txt 没有页面，得给源码视图——否则左侧永远是「原文不可用」。"""
    viewport = (REPO / "frontend" / "src" / "components" / "DocumentViewport.tsx").read_text(
        encoding="utf-8"
    )
    assert "SourceTextView" in viewport, "没有 markdown/txt 的源码视图"
    assert "payload.blob.text()" in viewport, "没有把文本类原文读出来"


def test_process_panel_consumes_progress_telemetry():
    """耗时遥测要真的用在界面上，不能只躺在 DB 里。

    面板从 `ProcessPanel` 换成了 `PageGrid`（逐页进度网格 + 降级链时间线），
    消费的还是同一份 `progress.stages / tiers / pages`。
    """
    panel = (REPO / "frontend" / "src" / "components" / "PageGrid.tsx").read_text(
        encoding="utf-8"
    )
    assert "stages" in panel and "tiers" in panel, "解析过程面板没有消费 stages/tiers"
    assert "fallback" in panel, "面板没标近似值标记"
    # 降级链必须读 `engine`——`router.py` 写的是 `engine` 不是 `plugin`。
    # 上一版读 `tier.plugin`，结果每档都显示成「档 N」，引擎名永不出现。
    assert "tier.engine" in panel, "降级链读的不是 engine 字段（会显示成「档 N」）"
