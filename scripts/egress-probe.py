"""外呼探针：连得上就退出 0。

气隙验收靠它断言「零外发」不是假阴性——同一个探针在有网场景连得上，
在断网场景必须连不上（ADR-008 细则 7）。
"""

from __future__ import annotations

import socket
import sys


def main() -> int:
    if len(sys.argv) < 3:
        print("用法: egress-probe.py <host> <port>", file=sys.stderr)
        return 2
    host, port = sys.argv[1], int(sys.argv[2])
    try:
        socket.create_connection((host, port), timeout=5).close()
    except OSError as exc:
        print(f"no-egress: {exc}")
        return 1
    print(f"egress-detected: {host}:{port}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
