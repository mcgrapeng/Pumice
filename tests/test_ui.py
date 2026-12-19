"""解析可视化界面的挂载与静态资源。

零构建：单页 HTML + 内联 CSS/JS，pdf.js 从 `vendor/` 本地加载——私有化
环境没有外网（ADR-008），也不该为了看个界面引入 Node 工具链。
"""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_ui_index_is_served(client: TestClient):
    response = client.get("/ui/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "Pumice 解析可视化" in response.text


def test_ui_redirects_to_directory_form(client: TestClient):
    """`/ui` 要重定向到 `/ui/`。

    页面里的相对引用以所在目录为基准——`/ui`（无尾斜杠）会把 `vendor/`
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


def test_ui_html_uses_absolute_vendor_path():
    """页面里的 vendor 引用必须是绝对路径。

    相对路径在 `/ui` 与 `/ui/` 两种入口下解析基准不同——绝对路径两种都对。
    """
    from pumice.ui import index_html

    html = index_html()
    assert '"/ui/vendor/pdf.min.mjs"' in html
    assert '"./vendor/pdf.min.mjs"' not in html


def test_ui_is_not_in_openapi_contract(client: TestClient):
    """界面不是契约的一部分——它只是渲染壳，数据仍走受保护的 API。"""
    spec = client.get("/openapi.json").json()
    assert "/ui" not in spec["paths"]
    assert "/ui/" not in spec["paths"]
    assert "/ui/vendor" not in spec["paths"]
