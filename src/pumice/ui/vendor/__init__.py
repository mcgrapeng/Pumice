"""pdf.js 静态资源（vendored）。

Mozilla PDF.js，Apache-2.0。原始仓库：https://github.com/mozilla/pdf.js
vendored 版本：4.10.38（`build/pdf.min.mjs` + `build/pdf.worker.min.mjs`）

**为什么 vendor 而不是走 CDN**：私有化交付的客户环境没有外网依赖
（ADR-008）。`LICENSE` 是上游的 Apache-2.0 原文，随包分发。

升级方法：

    cd src/pumice/ui/vendor
    for f in pdf.min.mjs pdf.worker.min.mjs; do
      curl -sL -o "$f" "https://cdn.jsdelivr.net/npm/pdfjs-dist@<版本>/build/$f"
    done
    curl -sL -o LICENSE https://raw.githubusercontent.com/mozilla/pdf.js/v<版本>/LICENSE
"""
