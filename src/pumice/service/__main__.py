"""`python -m pumice.service` 启动服务。"""

from __future__ import annotations

import uvicorn


def main() -> None:
    uvicorn.run("pumice.service.app:app", host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
