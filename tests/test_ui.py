"""解析可视化界面的挂载与静态资源。

**构建产物模式（默认）**：`frontend/` 里的 React 源码经 Vite 编译到
`ui/dist/`，随 wheel 分发。客户机零 Node、离线可用——Node 只存在于
开发机与 CI 编译阶段，编译完就是纯静态文件（ADR-014）。

**回退模式**：`ui/index.html` 是手写的单文件版本（内联 CSS/JS，pdf.js 从
`vendor/` 加载）。构建产物缺失时用它，保证「没编译也能看」。

两条路径都要能工作，所以静态资源（vendor 与 dist/assets）都得挂上。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


def test_ui_index_is_served(client: TestClient):
    response = client.get("/ui/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "Pumice 解析可视化" in response.text


def test_ui_deep_links_serve_the_app_shell(client: TestClient):
    """深链接刷新要回到页面，不能 404。

    操作台是多页应用（`/ui/files`、`/ui/jobs/<id>`、`/ui/settings`）。
    用户刷新或把 URL 发给同事时，服务端必须把 index.html 送过去让前端
    路由接手——否则一刷新就 404，多页就退化成了「只能从首页点进去」。
    """
    for path in ("/ui/files", "/ui/tasks", "/ui/settings", "/ui/jobs/abc123"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert "text/html" in response.headers["content-type"], path
        assert "Pumice 解析可视化" in response.text, path


def test_ui_fallback_does_not_shadow_the_api(client: TestClient):
    """SPA 回退不能吃掉 `/ui/api/*`。

    FastAPI 按注册顺序匹配路由：catch-all 挂在 API 之前会把整块 API
    变成 HTML。这里钉的是「API 依旧返回 JSON」，不只是 200。
    """
    # 这个 fixture 带的是 API Key 不是 UI 会话，所以 /ui/api/* 会 401/403——
    # 关键是它**依旧是 JSON 错误**，没有被 catch-all 换成 HTML。
    response = client.get("/ui/api/engines")
    assert response.status_code in (401, 403)
    assert response.headers["content-type"].startswith("application/json")
    assert "error" in response.json()


def test_ui_fallback_rejects_missing_assets(client: TestClient):
    """不存在的资源文件要 404，不能返回 index.html。

    否则浏览器会收到一个 MIME 为 text/html 的 “JS 文件”，报的错是
    「Expected a JavaScript-or-Wasm module script」——离真正的原因很远。
    """
    response = client.get("/ui/assets/definitely-not-here.js")
    assert response.status_code == 404


def test_ui_redirects_to_directory_form(client: TestClient):
    """`/ui` 要重定向到 `/ui/`。

    页面里的相对引用以所在目录为基准——`/ui`（无尾斜杠）会把 `assets/`
    解析到站点根目录去，静态资源全部 404。
    """
    response = client.get("/ui", follow_redirects=False)
    assert response.status_code in (301, 302, 307, 308)
    assert response.headers["location"].endswith("/ui/")


def test_pdfjs_is_vendored_locally(client: TestClient):
    """pdf.js 必须本地提供——私有化环境没有外网。"""
    for name in ("pdf.min.mjs", "pdf.worker.min.mjs"):
        response = client.get(f"/ui/vendor/{name}")
        assert response.status_code == 200, name
        assert len(response.content) > 100_000, name


def test_vendor_license_is_shipped(client: TestClient):
    """vendored 第三方代码要随包带上许可证原文。"""
    response = client.get("/ui/vendor/LICENSE")
    assert response.status_code == 200
    assert "Apache License" in response.text


def test_vendor_files_exist_in_package():
    """vendor 目录里的文件必须在源码树里存在（打包时才会带上）。"""
    from pumice.ui import UI_DIR, VENDOR_DIR

    assert (UI_DIR / "index.html").exists()
    assert (VENDOR_DIR / "pdf.min.mjs").exists()
    assert (VENDOR_DIR / "pdf.worker.min.mjs").exists()
    assert (VENDOR_DIR / "LICENSE").exists()


def test_pdfjs_extra_assets_are_vendored(client: TestClient):
    """pdf.js 的附加资源必须本地可访问。

    不配 cMapUrl/standardFontDataUrl/wasmUrl/iccUrl 时，CJK 非嵌入字体与
    JPX/JBIG2 扫描件会渲染成空白页（pdf.js 自己抛 API parameter 错误）。
    私有化环境没有外网，这些资源只能随包分发。
    """
    for name in (
        "pdfjs/cmaps/UniGB-UCS2-H.bcmap",
        "pdfjs/standard_fonts/FoxitFixed.pfb",
        "pdfjs/wasm/openjpeg.wasm",
        "pdfjs/wasm/jbig2.wasm",
    ):
        response = client.get(f"/ui/vendor/{name}")
        assert response.status_code == 200, name
        assert response.content, name


def test_pdfjs_assets_are_in_package():
    """附加资源必须真的在 wheel 的 package-data 里（否则客户机上又没了）。"""
    from pumice.ui import VENDOR_DIR

    assert (VENDOR_DIR / "pdfjs" / "cmaps").is_dir()
    assert (VENDOR_DIR / "pdfjs" / "standard_fonts").is_dir()
    assert (VENDOR_DIR / "pdfjs" / "wasm").is_dir()
    assert (VENDOR_DIR / "pdfjs" / "iccs").is_dir()


def test_ui_html_uses_absolute_vendor_path():
    """回退页面的 vendor 引用必须是绝对路径。

    相对路径在 `/ui` 与 `/ui/` 两种入口下解析基准不同——绝对路径两种都对。
    """
    from pumice.ui import INDEX_HTML

    html = INDEX_HTML.read_text(encoding="utf-8")
    assert '"/ui/vendor/pdf.min.mjs"' in html
    assert '"./vendor/pdf.min.mjs"' not in html


def test_build_assets_are_mounted(client: TestClient):
    """构建产物的静态资源要挂在 /ui/assets 下。"""
    from pumice.ui import DIST_ASSETS, has_build

    if not has_build():
        return  # 没编译过构建产物，跳过

    index = (DIST_ASSETS.parent / "index.html").read_text(encoding="utf-8")
    # 绝对路径（`/ui/assets/`）而非相对（`./assets/`）：操作台是多页应用，
    # 深链接刷新时浏览器会用当前 URL 解析相对引用，`./assets/` 会变成
    # `/ui/jobs/assets/...` 而全部 404。
    assert "/ui/assets/" in index, "构建产物要用绝对路径引用 assets"

    # 取一个真实存在的资源，验证挂载可用。
    asset = next(p.name for p in DIST_ASSETS.iterdir() if p.suffix == ".js")
    response = client.get(f"/ui/assets/{asset}")
    assert response.status_code == 200
    assert len(response.content) > 0


def test_build_assets_have_no_external_references():
    """构建产物里不能有外网引用——私有化环境没有外网。

    与 CI 门禁同源（frontend/scripts/check-external-refs.py）：两边各写一套
    白名单曾经导致 CI 失败而测试通过。
    """
    from pumice.ui import DIST_DIR, has_build

    if not has_build():
        return

    script = (
        Path(__file__).resolve().parents[1]
        / "frontend"
        / "scripts"
        / "check-external-refs.py"
    )
    if not script.exists():
        pytest.skip("检查脚本不在源码树里")

    proc = subprocess.run(
        [sys.executable, str(script), str(DIST_DIR)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"产物有外网引用：\n{proc.stdout}\n{proc.stderr}"


def test_build_output_is_in_package():
    """构建产物必须进 wheel——客户机没有 Node，不会现场编译。"""
    from pumice.ui import DIST_DIR, has_build

    if not has_build():
        return

    assert (DIST_DIR / "index.html").is_file()
    assert (DIST_DIR / "assets").is_dir()


def test_ui_is_not_in_openapi_contract(client: TestClient):
    """界面不是契约的一部分——它只是渲染壳，数据仍走受保护的 API。"""
    spec = client.get("/openapi.json").json()
    assert "/ui" not in spec["paths"]
    assert "/ui/" not in spec["paths"]
    assert "/ui/vendor" not in spec["paths"]
    assert "/ui/assets" not in spec["paths"]
