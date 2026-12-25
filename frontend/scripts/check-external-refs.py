#!/usr/bin/env python3
"""检查前端构建产物里有没有外网引用。

私有化交付的客户环境**没有外网**——产物里出现 CDN 地址就是事故。

**单一事实源**：CI 门禁与 pytest 都调这个脚本，避免两套白名单各说各话
（之前 CI 的白名单比测试的窄，导致 CI 自己失败而测试通过）。

允许的域名都是**文本字符串**，不是资源加载地址：
- XML/SVG/MathML 命名空间
- 库的报错提示链接（react.dev / motion.dev）
- 许可证 URL 与规范引用（apache.org / xfa.org / adobe.com）
- 库里的示例值（example.com / foo.bar）

用法：python3 scripts/check-external-refs.py <dist_dir>
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

# 允许出现的域名（逐个核实过，全是文本常量而非资源加载地址）。
ALLOWED_HOSTS = (
    "w3.org",  # XML/SVG/MathML 命名空间
    "react.dev",  # React 错误提示链接
    "motion.dev",  # Motion 错误提示链接
    "tailwindcss.com",  # Tailwind 警告链接
    "example.com",  # 库里的示例值
    "foo.bar",  # 库里的示例值
    "apache.org",  # pdf.js 的 Apache-2.0 许可证 URL
    "xfa.org",  # pdf.js 的 XFA 规范引用
    "adobe.com",  # pdf.js 的 XFA 命名空间
    "github.com",  # 许可证与文档链接
    "mozilla.org",  # pdf.js 的 Mozilla 引用
    "base-ui.com",  # Base UI 的 production-error 提示链接
    "reactrouter.com",  # react-router 的「必须在 data router 内使用」报错链接
    "localhost",  # react-router 内部 `new URL("http://localhost")` 的解析基准，从不发请求
)

URL_PATTERN = re.compile(r"https?://([a-zA-Z0-9.-]+)")
SCANNED_SUFFIXES = (".js", ".mjs", ".css", ".html")


def find_external_refs(dist_dir: Path) -> list[tuple[str, str]]:
    """返回 (相对路径, 域名) 列表。空列表表示干净。"""
    hits: list[tuple[str, str]] = []
    for path in sorted(dist_dir.rglob("*")):
        if not path.is_file() or path.suffix not in SCANNED_SUFFIXES:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for host in URL_PATTERN.findall(text):
            if not any(host.endswith(h) for h in ALLOWED_HOSTS):
                hits.append((str(path.relative_to(dist_dir)), host))
    return hits


def main() -> int:
    if len(sys.argv) < 2:
        print("用法: check-external-refs.py <dist_dir>", file=sys.stderr)
        return 2
    dist_dir = Path(sys.argv[1]).resolve()
    if not dist_dir.is_dir():
        print(f"产物目录不存在：{dist_dir}", file=sys.stderr)
        return 2

    hits = find_external_refs(dist_dir)
    if hits:
        print("产物里出现外网引用（私有化环境无外网，这是事故）：", file=sys.stderr)
        for path, host in hits:
            print(f"  {path}: {host}", file=sys.stderr)
        return 1

    print(f"产物无外网引用（扫了 {dist_dir}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
