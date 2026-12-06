"""`python -m pumice.service` 启动服务。"""

from __future__ import annotations

import os

import uvicorn

from pumice.observability import setup_logging, setup_tracing


def main() -> None:
    setup_logging()
    # 端点不配就不导出 span：默认零出网（NFR-OFF-6）
    setup_tracing("pumice", os.environ.get("PUMICE_OTLP_ENDPOINT"))
    uvicorn.run(
        "pumice.service.app:app",
        host=os.environ.get("PUMICE_HOST", "127.0.0.1"),
        port=int(os.environ.get("PUMICE_PORT", "8000")),
    )


if __name__ == "__main__":
    main()
